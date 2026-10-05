"""Read-only validation of the pinned aria2 1.37 HTTP control-file format."""
from pathlib import Path
import struct

from mediadock.services.http_file_source import FileTransferError


def inspect_control(part: Path, expected_size: int | None) -> dict:
    """Validate piece maps, never infer completed bytes from a sparse file's size."""
    try:
        control = Path(str(part) + ".aria2")
        if not part.is_file() or not control.is_file() or control.stat().st_size > 16 * 1024 * 1024:
            raise ValueError
        data = control.read_bytes()
        offset = 0
        def read(fmt):
            nonlocal offset
            value = struct.unpack_from(fmt, data, offset)
            offset += struct.calcsize(fmt)
            return value
        def bitmap(length, bits):
            nonlocal offset
            if length != (bits + 7)//8 or offset+length > len(data):
                raise ValueError
            result = data[offset:offset+length]
            offset += length
            if bits % 8 and result and result[-1] & ((1 << (8-bits%8))-1):
                raise ValueError
            return result
        def set_bits(value, count):
            return (i for i in range(count) if value[i//8] & (128 >> (i%8)))
        version, extension, infohash, piece, total, upload, length = read(">HIIIQQI")
        if version != 1 or extension or infohash or upload or not piece or not 0 < total < 2**63:
            raise ValueError
        if expected_size is None or total != expected_size:
            raise ValueError
        count = (total+piece-1)//piece
        complete = bitmap(length, count)
        allocated_length = part.stat().st_size
        completed = 0
        for index in set_bits(complete, count):
            end = min(total, (index+1)*piece)
            if allocated_length < end:
                raise ValueError
            completed += end-index*piece
        whole = completed
        inflight, = read(">I")
        if inflight > count:
            raise ValueError
        seen = set()
        for _ in range(inflight):
            index, size, length = read(">III")
            if index >= count or index in seen or complete[index//8] & (128 >> (index%8)):
                raise ValueError
            seen.add(index)
            if size != min(piece, total-index*piece):
                raise ValueError
            blocks = (size+16383)//16384
            progress = bitmap(length, blocks)
            for block in set_bits(progress, blocks):
                end = min(size, (block+1)*16384)
                if allocated_length < index*piece+end:
                    raise ValueError
                completed += end-block*16384
        if offset != len(data):
            raise ValueError
        return {"size": total, "piece_length": piece, "completed_piece_bytes": whole,
                "completed_bytes": completed, "inflight_pieces": inflight}
    except (OSError, ValueError, struct.error, OverflowError):
        raise FileTransferError("resume", "无法续传：部分文件或 .aria2 控制文件无效，已保留现有数据") from None
