__all__ = ["entry"]
import s3_ops

def invoke_action(wire_op, size):
    fn_name = wire_op.replace("-", "_")
    fn = getattr(s3_ops, fn_name)
    return fn(size)

def entry():
    return invoke_action("s3-put-object", 44)
