import argparse
import importlib
import sys

from ilbench import PROJECT_NAME
from ilbench.commands import CLI_COMMANDS as COMMANDS


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    parser = argparse.ArgumentParser(prog='ilbench', description=f'{PROJECT_NAME} CLI')
    parser.add_argument('command', choices=[*COMMANDS, 'studio'])
    parser.add_argument('args', nargs=argparse.REMAINDER)
    parsed = parser.parse_args(args)

    if parsed.command == 'studio':
        from ilbench.server.app import main as studio_main

        studio_main()
        return 0

    module = importlib.import_module(COMMANDS[parsed.command])
    return module.main(parsed.args)


if __name__ == '__main__':
    raise SystemExit(main())
