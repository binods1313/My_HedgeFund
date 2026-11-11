"""Client API for the research worker pipe."""

from engine.worker.protocol_validation import decode_request
from engine.worker.frames import decode_response_frame, frame
from engine.worker.pipe_native import open_client
from engine.worker.pipe_security import WORKER_SID


def exchange(request_bytes: bytes) -> dict:
    request = decode_request(request_bytes)
    with open_client() as connection:
        connection.authenticate(WORKER_SID)
        connection.write_frame(frame(request_bytes))
        return decode_response_frame(connection.read_frame(), request)
