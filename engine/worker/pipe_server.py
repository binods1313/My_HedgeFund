"""Single-request server API for the research worker pipe."""

from collections.abc import Callable

from engine.worker.protocol_validation import decode_response
from engine.worker.frames import decode_request_frame, frame
from engine.worker.pipe_native import open_server
from engine.worker.pipe_security import ENGINE_SID


def serve_once(evaluate: Callable[[bytes], bytes]) -> None:
    with open_server() as connection:
        connection.authenticate(ENGINE_SID)
        request_frame = connection.read_frame()
        request = decode_request_frame(request_frame)
        response = evaluate(request_frame[4:])
        decode_response(response, request)
        connection.write_frame(frame(response))
