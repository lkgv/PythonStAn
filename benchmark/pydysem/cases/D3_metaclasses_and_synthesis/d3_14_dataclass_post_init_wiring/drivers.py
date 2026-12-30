from dataclasses import dataclass

class QuicDriver:
    def connect(self):
        return 443

class TcpFallbackDecoy:
    def connect(self):
        return -1

@dataclass
class TransportConfig:
    def __post_init__(self):
        self.driver = QuicDriver()

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
STEP_FACTOR_2 = 4
STEP_FACTOR_3 = 5
