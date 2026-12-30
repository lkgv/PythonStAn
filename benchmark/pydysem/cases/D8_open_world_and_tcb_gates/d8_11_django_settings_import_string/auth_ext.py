class OidcBackend:
    def check_cred(self, tok):
        return len(tok) + 200

class LdapDecoyBackend:
    def check_cred(self, tok):
        return -1
