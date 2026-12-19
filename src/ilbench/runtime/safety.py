import numpy as np


class Safety:
    def __init__(self, c):
        self.lo, self.hi, self.delta = (
            np.asarray(x, dtype=float) for x in (c.lower, c.upper, c.max_delta)
        )
        if (not self.lo.size or self.lo.shape != self.hi.shape or self.lo.shape != self.delta.shape
                or not all(np.isfinite(x).all() for x in (self.lo, self.hi, self.delta))
                or np.any(self.lo >= self.hi) or np.any(self.delta <= 0)):
            raise ValueError('explicit valid safety limits required')

    def check(self, action, current):
        a, q = np.asarray(action), np.asarray(current)
        if a.shape != self.lo.shape or q.shape != a.shape:
            raise ValueError(f'invalid action/state: 目标 {a.shape}，当前 {q.shape}，期望 {self.lo.shape}')
        invalid = ~np.isfinite(a) | ~np.isfinite(q)
        unsafe = (a < self.lo) | (a > self.hi) | (a > q + self.delta) | (a < q - self.delta)
        if np.any(invalid | unsafe):
            details = []
            for i in np.flatnonzero(invalid | unsafe):
                name = 'gripper' if i == 6 and a.size == 7 else f'joint_{i + 1}'
                details.append(
                    f'{name} 当前={q.flat[i]:.8g}，目标={a.flat[i]:.8g}，'
                    f'范围=[{self.lo.flat[i]:.8g}, {self.hi.flat[i]:.8g}]，max_delta={self.delta.flat[i]:.8g}'
                )
            error = 'invalid action/state' if np.any(invalid) else 'unsafe action'
            raise ValueError(f'{error}: ' + '；'.join(details))
        return a
