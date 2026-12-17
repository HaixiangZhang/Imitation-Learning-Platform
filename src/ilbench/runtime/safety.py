import numpy as np
class Safety:
    def __init__(self,c):
        self.lo,self.hi,self.delta=map(lambda x:np.asarray(x,dtype=float),(c.lower,c.upper,c.max_delta))
        if not self.lo.size or self.lo.shape!=self.hi.shape or self.lo.shape!=self.delta.shape or not all(np.isfinite(x).all() for x in (self.lo,self.hi,self.delta)) or np.any(self.lo>=self.hi) or np.any(self.delta<=0): raise ValueError('explicit valid safety limits required')
    def check(self,action,current):
        a=np.asarray(action); q=np.asarray(current)
        if a.shape!=self.lo.shape or q.shape!=a.shape or not np.isfinite(a).all() or not np.isfinite(q).all(): raise ValueError('invalid action/state')
        if np.any(a<self.lo) or np.any(a>self.hi) or np.any(a>q+self.delta) or np.any(a<q-self.delta): raise ValueError('unsafe action')
        return a
