__all__ = ["entry"]
import shards

def entry():
    host = shards.TargetHost()
    shards.install_op(host, "commit", shards.commit_shard_tx)
    return host.op_commit(27)
