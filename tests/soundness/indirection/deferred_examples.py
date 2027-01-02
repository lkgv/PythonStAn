"""Synthetic cases for the deferred constructor carrier."""

from tests.soundness.indirection.fixture import world

__all__ = ("BASE", "USERS", "world")

BASE = """class Deferred:
    def __init__(self, target, *pieces, title=None, **settings):
        self.cls=target
        self.pieces=pieces
        self.settings=settings
    def render(self, owner, **attrs):
        kw=dict(self.settings, attached=owner, **attrs)
        return self.cls(*self.pieces, **kw)

class Abstract:
    def __new__(cls, *args, **kwargs):
        if 'attached' in kwargs:
            return super().__new__(cls)
        return Deferred(cls,*args,**kwargs)
    def __init__(self, value, *, attached):pass
class Alpha(Abstract): pass
class Beta(Abstract):
    def __init__(self, value, *, attached, flag):pass
"""
USERS = """class Owner:
    control=Alpha(1,title='first')
    option=Beta(2,flag=True)

def maker(factory,*args,**kwargs):
    return Deferred(factory,*args,**kwargs)
def use(owner):
    one=Alpha(1)
    two=Beta(2)
    return one.render(owner),two.render(owner, flag=True)
"""
MERGES = """def bind(self,x,**more):
    kw={**self.kwargs,'x':x,**more}
    kw.update({'z':1})
    kw['b']=2
    alias=dict(self.kwargs, x=x, **more)
    return self.cls(*self.args,**kw),self.cls(*(x,*self.args),**alias)
"""
