"""The Pi end of the USB link to the Pico front end.

The Pico speaks newline-delimited JSON (see c/lt_session.h). A reply to
"read" is followed by a block of run-length-encoded sample bytes. A reader
thread splits the stream into replies, events and data blocks.
"""
import glob
import itertools
import json
import os
import queue
import threading


class LinkError(Exception):
    pass


class PicoLink:
    def __init__(self, read, write, close=None, empty_means_eof=False):
        """read(n) returns up to n bytes; write(bytes) sends.

        An empty read is a timeout for a serial port, and end of stream for a
        pipe (empty_means_eof).
        """
        self._read = read
        self._empty_means_eof = empty_means_eof
        self._write = write
        self._close = close
        self._ids = itertools.count(1)
        self._replies = {}
        self._replies_lock = threading.Lock()
        self._send_lock = threading.Lock()
        self.on_event = lambda event: None
        self._closed = False
        self._reader = threading.Thread(target=self._read_loop, name='pico-link', daemon=True)
        self._reader.start()

    # ---- constructors ----

    @classmethod
    def open_serial(cls, port=None, baudrate=115200):
        import serial  # pyserial
        port = port or find_pico_port()
        if port is None:
            raise LinkError('no Pico found on USB; plug it in or pass the port')
        ser = serial.Serial(port, baudrate=baudrate, timeout=0.1)
        ser.reset_input_buffer()
        return cls(ser.read, ser.write, ser.close)

    @classmethod
    def from_process(cls, proc):
        """Talk to the Linux simulator over its stdin and stdout pipes."""
        out_fd = proc.stdout.fileno()

        def write(data):
            proc.stdin.write(data)
            proc.stdin.flush()

        def close():
            proc.terminate()
            proc.wait(timeout=5)

        return cls(lambda n: os.read(out_fd, n), write, close, empty_means_eof=True)

    # ---- requests ----

    def request(self, cmd, timeout=5.0, **params):
        if self._closed:
            raise LinkError('link closed')
        msg_id = next(self._ids)
        slot = queue.Queue(maxsize=1)
        with self._replies_lock:
            self._replies[msg_id] = slot
        line = json.dumps({'cmd': cmd, 'id': msg_id, **params}, separators=(',', ':'))
        with self._send_lock:
            self._write(line.encode() + b'\n')
        try:
            reply = slot.get(timeout=timeout)
        except queue.Empty:
            raise LinkError(f'no reply to {cmd} within {timeout} s') from None
        finally:
            with self._replies_lock:
                self._replies.pop(msg_id, None)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def close(self):
        self._closed = True
        if self._close:
            self._close()

    # ---- reader ----

    def _read_loop(self):
        buf = bytearray()
        pending = None   # reply waiting for its data block
        try:
            while not self._closed:
                try:
                    chunk = self._read(4096)
                except (OSError, ValueError, TypeError):
                    break   # port closed or unplugged
                if not chunk:
                    if self._empty_means_eof:
                        break
                    continue
                buf += chunk
                while True:
                    if pending is not None:
                        need = pending['bytes']
                        if len(buf) < need:
                            break
                        pending['data'] = bytes(buf[:need])
                        del buf[:need]
                        self._deliver(pending)
                        pending = None
                        continue
                    nl = buf.find(b'\n')
                    if nl < 0:
                        break
                    line = bytes(buf[:nl]).strip()
                    del buf[:nl + 1]
                    if not line:
                        continue
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue   # noise on the line, e.g. at USB connect
                    if 'event' in msg:
                        try:
                            self.on_event(msg)
                        except Exception:
                            pass
                    elif msg.get('ok') and 'bytes' in msg:
                        pending = msg
                    else:
                        self._deliver(msg)
        finally:
            with self._replies_lock:
                for slot in self._replies.values():
                    slot.put(LinkError('link closed'))

    def _deliver(self, msg):
        with self._replies_lock:
            slot = self._replies.get(msg.get('id'))
        if slot is not None:
            slot.put(msg)


def find_pico_port():
    ports = sorted(glob.glob('/dev/serial/by-id/usb-Raspberry_Pi_Pico*'))
    if ports:
        return ports[0]
    acm = sorted(glob.glob('/dev/ttyACM*'))
    return acm[0] if acm else None
