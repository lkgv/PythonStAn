__all__ = ["entry"]
import pipeline

def exec_s1(pipe):
    fn = getattr(pipe, "s_1")
    return fn(25)

def entry():
    return exec_s1(pipeline.mount_steps())
