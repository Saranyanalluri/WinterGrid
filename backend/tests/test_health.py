import json
from http import HTTPStatus
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from threading import Thread

from wintergrid.server import HealthHandler


def test_health_over_http():
    with ThreadingHTTPServer(("127.0.0.1", 0), HealthHandler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            connection.request("GET", "/api/health")
            response = connection.getresponse()

            assert response.status == HTTPStatus.OK
            assert response.getheader("Content-Type") == "application/json"
            assert json.loads(response.read()) == {
                "service": "wintergrid",
                "status": "ok",
            }
        finally:
            connection.close()
            server.shutdown()
            thread.join()
