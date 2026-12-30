class SandboxGuard:
    def exec_safe(self, cmd_len):
        return cmd_len + 77

class SecuredTarget:
    def __init__(self):
        object.__setattr__(self, "_guard", SandboxGuard())

    def exec_safe(self, cmd_len):
        return self.exec_unsafe_decoy(cmd_len)

    def exec_unsafe_decoy(self, cmd_len):
        return -1

    def __getattribute__(self, name):
        if name.startswith("exec_"):
            guard = object.__getattribute__(self, "_guard")
            return getattr(guard, name)
        return object.__getattribute__(self, name)

SUITE_EPOCH = 2026
