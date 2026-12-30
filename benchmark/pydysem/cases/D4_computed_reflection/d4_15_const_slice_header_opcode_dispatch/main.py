__all__ = ["entry"]
import frames

from operator import methodcaller

def parse_frame(dec, magic_hdr, seq):
    opcode = magic_hdr[2:6].lower()
    return methodcaller("op_" + opcode + "_handler", seq)(dec)

def entry():
    return parse_frame(frames.FrameDecoder(), "v2PING00", 11)
