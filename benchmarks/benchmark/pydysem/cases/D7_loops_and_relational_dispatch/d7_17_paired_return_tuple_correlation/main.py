__all__ = ["entry"]
import codecs_pair

def transcode(raw):
    parser, ser = codecs_pair.get_pair("bin")
    mid = parser.load(raw)
    return ser.dump(mid)

def entry():
    _ = codecs_pair.get_pair("txt")
    return transcode("abcd")
