#!/usr/bin/env bash
# 从用户提供的 ssh-setup.sh 适配。信任与身份由 OpenSSH 管理，不在项目中写入 state.conf。
set -euo pipefail
umask 077
export LC_ALL=C
usage() {
    cat <<'HELP'
bash scripts/ssh-setup.sh host   -t user@host[:port] [-L 9000:9000] [-k KEY]
bash scripts/ssh-setup.sh server [--pubkey-file KEY.pub | --pubkey 'ssh-ed25519 ...']
bash scripts/ssh-setup.sh verify -t alias [-L 9000:9000] [-k KEY] [--health]
host 首次设置，server 在 GPU 电脑核对并登记公钥，verify 仅验收。
-L 指定本地端口或本地:服务端口。--health 隐藏输入令牌并检查 /health。
--dry-run 仅显示计划，不读取密钥、不修改文件、不联网。
HELP
}
die() { printf '%s\n' "$*" >&2; exit 1; }
confirm() {
    local answer
    [[ -t 0 ]] || die '请在交互终端中核对并确认。'
    read -r -p "$1 [y/N] " answer
    [[ $answer == y || $answer == Y ]] || die '未确认，已取消。'
}
port() {
    [[ $1 =~ ^[0-9]{1,5}$ ]] && (( 10#$1 >= 1 && 10#$1 <= 65535 )) || die '端口必须为 1 至 65535。'
    printf '%d' "$((10#$1))"
}

ROLE=${1:-help}
case $ROLE in
    -h|--help|help) usage; exit 0 ;;
    host|server|verify) shift ;;
    *) die '请选择 host、server 或 verify。' ;;
esac
TARGET= KEY= PUBKEY_TEXT= PUBKEY_FILE= FWD_SPEC= DRY=0 HEALTH=0
while (($#)); do
    case $1 in
        -t|--target) TARGET=${2:?}; shift ;;
        -k|--key) KEY=${2:?}; shift ;;
        -L|--forward) FWD_SPEC=${2:?}; shift ;;
        --pubkey) PUBKEY_TEXT=${2:?}; shift ;;
        --pubkey-file) PUBKEY_FILE=${2:?}; shift ;;
        --health) HEALTH=1 ;;
        --dry-run) DRY=1 ;;
        -h|--help) usage; exit 0 ;;
        *) die '不支持的参数，请查看 --help。' ;;
    esac
    shift
done

do_server() {
    local key kind blob rest file="$HOME/.ssh/authorized_keys"
    [[ -z $TARGET$KEY$FWD_SPEC && $HEALTH == 0 ]] || die 'server 只接收公钥。'
    [[ -z $PUBKEY_FILE || -z $PUBKEY_TEXT ]] || die '只允许一个公钥来源。'
    if (( DRY )); then echo '确认公钥指纹后追加到 ~/.ssh/authorized_keys'; return; fi
    if [[ -n $PUBKEY_FILE ]]; then
        key=$(cat -- "$PUBKEY_FILE")
    elif [[ -n $PUBKEY_TEXT ]]; then
        key=$PUBKEY_TEXT
    else
        read -r -p '粘贴工作站的一行 SSH 公钥：' key
    fi
    [[ $key != *$'\n'* && $key != *$'\r'* ]] || die '只允许一行公钥。'
    read -r kind blob rest <<< "$key"
    [[ $kind =~ ^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)|sk-ssh-ed25519@openssh.com|sk-ecdsa-sha2-nistp256@openssh.com)$ ]] ||
        die '请提供 OpenSSH 公钥，不要粘贴私钥或令牌。'
    key="$kind $blob"
    printf '%s\n' "$key" | ssh-keygen -lf - || die '公钥无效。'
    [[ ! -L $file ]] || die '请手动检查 authorized_keys 符号链接。'
    if [[ -f $file ]] && awk -v b="$blob" '!/^ *#/ {for(i=2;i<=NF;i++) if($i==b) found=1} END{exit !found}' "$file"; then
        echo '公钥已存在，保留原授权限制。'
        return
    fi
    confirm "确认指纹与工作站一致，并允许该密钥登录当前账号 $(id -un)？"
    mkdir -p "$HOME/.ssh"
    chmod 700 "$HOME/.ssh"
    touch "$file"
    chmod 600 "$file"
    if [[ -s $file && -n $(tail -c 1 "$file") ]]; then printf '\n' >>"$file"; fi
    printf '%s\n' "$key" >>"$file"
    echo '已登记公钥，请回到工作站运行 verify。'
}
if [[ $ROLE == server ]]; then do_server; exit 0; fi

[[ -z $PUBKEY_FILE$PUBKEY_TEXT ]] || die '公钥只用于 server。'
[[ $TARGET =~ ^([a-zA-Z0-9_.][a-zA-Z0-9_.-]*@)?[a-zA-Z0-9_][a-zA-Z0-9_.-]*(:[0-9]{1,5})?$ ]] ||
    die '请填写 SSH 别名或 user@host[:port]。'
DEST=${TARGET%%:*}
FWD_SPEC=${FWD_SPEC:-9000}
[[ $FWD_SPEC =~ ^[0-9]{1,5}(:[0-9]{1,5})?$ ]] || die '仅允许本地端口或本地:服务端口。'
LOCAL_PORT=$(port "${FWD_SPEC%%:*}")
REMOTE_PORT=$(port "${FWD_SPEC##*:}")
FORWARD="127.0.0.1:$LOCAL_PORT:127.0.0.1:$REMOTE_PORT"
ssh_base=(-o ConnectTimeout=8 -o ForwardAgent=no -o PreferredAuthentications=publickey)
if [[ $TARGET == *:* ]]; then ssh_base+=(-p "$(port "${TARGET##*:}")"); fi
if [[ -n $KEY ]]; then ssh_base+=(-o IdentitiesOnly=yes -i "$KEY"); fi
if (( DRY )); then
    printf '%s %s → %s\n' "$ROLE" "$TARGET" "$FORWARD"
    exit 0
fi

# 保留别名里的 Port、User 和 IdentityFile，不自动替换已登记的主机密钥。
if [[ $ROLE == host ]]; then
    if [[ -z $KEY ]]; then
        while read -r tag path; do
            [[ $tag == identityfile ]] || continue
            path=${path/#\~/$HOME}
            if [[ -f $path ]]; then KEY=$path; break; fi
        done < <(ssh -G "${ssh_base[@]}" "$DEST")
        KEY=${KEY:-$HOME/.ssh/id_ed25519}
    fi
    if [[ ! -f $KEY ]]; then
        [[ ! -e $KEY.pub ]] || die '已有同名公钥，请先检查密钥路径。'
        confirm "生成 Ed25519 密钥 $KEY？"
        mkdir -p "$(dirname -- "$KEY")"
        ssh-keygen -t ed25519 -f "$KEY"
    fi
    if [[ -f $KEY.pub ]]; then
        echo '工作站公钥及指纹，请在服务器端核对：'
        cat -- "$KEY.pub"
        ssh-keygen -lf "$KEY.pub"
    else
        echo '找不到配套公钥文件，请向管理员核实该密钥。'
    fi
    echo '仅在主机指纹与服务器提供的指纹一致时确认。已加密私钥需先加载到 ssh-agent。'
    trust=ask
else
    trust=yes
    ssh_base+=(-o BatchMode=yes)
fi

# 独立短时控制连接。开启转发并等待 OpenSSH 确认本地绑定后再探活。
if (( HEALTH )); then
    read -rs -p '服务令牌：' token
    printf '\n'
    [[ $token =~ ^[[:graph:]]+$ ]] || die '令牌格式无效。'
fi
tmp=$(mktemp -d)
cleanup() {
    if [[ -S $tmp/control ]]; then
        ssh "${ssh_base[@]}" -S "$tmp/control" -O exit "$DEST" >/dev/null 2>&1 || true
    fi
    rmdir "$tmp" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 1' INT TERM HUP
ssh "${ssh_base[@]}" -o StrictHostKeyChecking="$trust" -o UpdateHostKeys=no -o ControlPersist=30s \
    -fNT -M -S "$tmp/control" -o ExitOnForwardFailure=yes -L "$FORWARD" "$DEST" ||
    die '连接失败。检查主机指纹、公钥授权及端口占用，配置完成后运行 verify。'
ssh "${ssh_base[@]}" -S "$tmp/control" -O check "$DEST" || die '临时隧道未建立。'
echo "SSH 登录成功，本机端口已绑定：$FORWARD。服务就绪状态需单独检查。"
if (( HEALTH )); then
    printf 'Authorization: Bearer %s\n' "$token" | curl -q --noproxy '*' -fsS --max-time 8 \
        -H @- "http://127.0.0.1:$LOCAL_PORT/health"
    printf '\n'
fi
echo '自检结束后关闭临时隧道。请回到工作台点击「一键连接」。'
