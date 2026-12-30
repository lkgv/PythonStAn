__all__ = ["entry"]
import nodes

def entry():
    _ = nodes.inspect_node(nodes.UserDecoyNode(), False)
    return nodes.inspect_node(nodes.OrderNode(), True)
