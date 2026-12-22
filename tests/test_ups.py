"""Tests of reading the charge of the UPS from Eaton IPP against a faked IPP served
over HTTP: the login of its web page, the session kept between cycles, the lowest
charge over its UPS, whether they have AC, and the errors that leave them unknown
(UC7-R2, UC7-R3, UC7-R11).

The answers of the data services are the ones IPP 1.73 gave its browser page, kept in
tests/data/ipp. The login answers were not recorded; their shape is what the page's
user_settings.js reads out of them, and matches the lengths IPP reported for them.
"""

import contextlib
import copy
import http.cookies
import json
import socket
import ssl
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from zabbixvms.config import UpsConfig
from zabbixvms.ups import IppClient, IppError, encode_password

DATA = Path(__file__).resolve().parent / "data" / "ipp"
NODE_ID = "GA10R14030"
AC_PRESENT = "UPS.PowerSummary.PresentStatus.ACPresent"
PASSWORD = "test-password"

# A self-signed certificate for CN=localhost with its key, made for these tests only,
# the way IPP serves one of its own.
TEST_CERTIFICATE = DATA / "self-signed-test-only.pem"

# An answer that is none: the connection is closed without a byte, the way IPP turns
# down a request it will not serve.
DROP = object()


def recorded(action):
    return json.loads((DATA / f"{action}.json").read_text(encoding="utf-8"))


class FakeIpp:
    """The services of IPP the agent talks to, answering the way IPP 1.73 does."""

    def __init__(self):
        self.challenges = iter(f"{index:040x}" for index in range(1, 1000))
        self.challenge = None
        self.sessions = set()
        self.requests = []
        self.node_list = recorded("getNodeData")
        self.node_data = recorded("loadNodeData")
        # What a data service answers to a session it does not know. On the server IPP
        # closed the connection of a data request without the session in a cookie;
        # that it treats an expired session alike is likely but not recorded.
        self.stale_answer = DROP
        self.broken = {}
        # Actions that hang, as an IPP that stopped answering does.
        self.hang = set()
        self.delay = 0

    def add_ups(self, node_id, charge, tag="DEV,UPS,SDN,PWS"):
        """Put another power source beside the recorded UPS."""
        self.node_list["data"].append({"nodeID": node_id, "System.Tag": tag})
        node = copy.deepcopy(self.node_data["nodeData"][NODE_ID])
        node["System.Tag"] = tag
        node["UPS.PowerSummary.RemainingCapacity"] = charge
        self.node_data["nodeData"][node_id] = node

    def node(self, node_id=NODE_ID):
        return self.node_data["nodeData"][node_id]

    def expire_sessions(self):
        self.sessions.clear()

    def logins(self):
        return [form for action, form in self.requests if action == "loginUser"]

    def answer(self, action, form):
        """Body of the answer, as text, to one request of the page."""
        self.requests.append((action, form))
        if action in self.broken:
            return self.broken[action]
        if action == "queryLoginChallenge":
            self.challenge = next(self.challenges)
            return json.dumps({"challenge": self.challenge})
        if action == "loginUser":
            if form.get("login") == "admin" and \
                    form.get("password") == encode_password(PASSWORD, self.challenge):
                session = f"{len(self.requests):040x}"
                self.sessions.add(session)
                return json.dumps({"success": True, "sessionID": session, "maxAge": 900,
                                   "passwordMustBeChanged": False})
            return json.dumps({"success": False})
        # IPP 1.73 on the server served a data request only with the session in the
        # cookie sessionID; the page sends it in the form as well.
        if form.get("_cookie") is None:
            return DROP
        if form.get("_cookie") not in self.sessions or form.get("sessionID") not in self.sessions:
            if self.stale_answer is DROP or isinstance(self.stale_answer, int):
                return self.stale_answer
            return json.dumps(self.stale_answer)
        if action == "getNodeData":
            return json.dumps(self.node_list)
        if action == "loadNodeData":
            asked = json.loads(form["nodes"])
            return json.dumps({"nodeData": {node_id: data for node_id, data
                                            in self.node_data["nodeData"].items()
                                            if node_id in asked}})
        raise AssertionError(f"the agent has no business calling {action}")


@contextlib.contextmanager
def serve(fake, tls=False):
    """Serve the faked IPP on a free port of this machine, over TLS if asked, while
    the block runs."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            path, _, query = self.path.partition("?")
            action = urllib.parse.parse_qs(query)["action"][0]
            length = int(self.headers["Content-Length"])
            form = dict(urllib.parse.parse_qsl(self.rfile.read(length).decode("utf-8")))
            form["_service"] = path
            cookie = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
            form["_cookie"] = cookie["sessionID"].value if "sessionID" in cookie else None
            if action in fake.hang:
                fake.requests.append((action, form))
                time.sleep(1)
                self.close_connection = True
                return
            time.sleep(fake.delay)
            answer = fake.answer(action, form)
            if answer is DROP:
                self.close_connection = True
                return
            if isinstance(answer, int):
                self.send_error(answer)
                return
            body = answer.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/x-javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    scheme = "http"
    if tls:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(TEST_CERTIFICATE)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        scheme = "https"
    # A short poll keeps the shutdown after each test from waiting half a second.
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02},
                              daemon=True)
    thread.start()
    fake.url = f"{scheme}://127.0.0.1:{server.server_address[1]}"
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def ipp():
    """A faked IPP listening on a free port of this machine."""
    fake = FakeIpp()
    with serve(fake):
        yield fake


@pytest.fixture
def ipp_over_tls():
    """The faked IPP behind a self-signed certificate, as IPP serves itself."""
    fake = FakeIpp()
    with serve(fake, tls=True):
        yield fake


def client_of(ipp, password=PASSWORD, **kwargs):
    return IppClient(UpsConfig(enabled=True, url=ipp.url, login="admin",
                               password=password), **kwargs)


def test_the_password_is_hashed_the_way_the_page_of_ipp_does():
    """UC7-R2: HMAC-SHA1 keyed by the SHA1 of the password in hex, over the challenge.

    The first expected value was computed by SHA1 and HMAC of IPP's own libs/utils.js,
    run under Windows Script Host; the second by hashlib and hmac with the same recipe,
    which gives that first value too.
    """
    assert encode_password("admin", "0123456789abcdef") == \
        "be4a6371f71278de2e63b68fdbd25d01234bd7ac"
    assert encode_password("test-password", "c2VjcmV0LWNoYWxsZW5nZQ==") == \
        "fb2dd27239c046c681607103cc0787ce0dac90c8"


def test_the_charge_is_the_remaining_capacity_of_the_ups(ipp):
    """UC7-R2: ups.charge is UPS.PowerSummary.RemainingCapacity."""
    ipp.node()["UPS.PowerSummary.RemainingCapacity"] = 87

    assert client_of(ipp).state().charge == 87


def test_the_recorded_ups_is_fully_charged(ipp):
    """What IPP 1.73 reported for the UPS on USB when it was recorded."""
    assert client_of(ipp).state().charge == 100


def test_the_agent_logs_in_the_way_the_page_of_ipp_does(ipp):
    """UC7-R2: a challenge first, then the login with the password hashed over it."""
    client_of(ipp).state().charge

    actions = [action for action, _ in ipp.requests]
    assert actions[:2] == ["queryLoginChallenge", "loginUser"]
    challenge_request, login = ipp.requests[0][1], ipp.requests[1][1]
    assert challenge_request["_service"] == "/server/user_srv.js"
    assert login["_service"] == "/server/user_srv.js"
    assert login["login"] == "admin"
    assert login["password"] == encode_password(PASSWORD, f"{1:040x}")
    assert PASSWORD not in json.dumps(ipp.requests)


def test_the_ups_are_found_and_read_with_the_session(ipp):
    """UC7-R2: the power sources are listed, then their data read, both in a session."""
    client_of(ipp).state().charge

    reads = ipp.requests[2:]
    assert [(form["_service"], action) for action, form in reads] == [
        ("/server/data_srv.js", "getNodeData"), ("/server/data_srv.js", "loadNodeData")]
    assert all(form["sessionID"] in ipp.sessions for _, form in reads)
    assert json.loads(reads[1][1]["nodes"]) == [NODE_ID]


def test_the_session_is_kept_between_cycles(ipp):
    """UC7-R2: one login serves every cycle while IPP takes the session."""
    client = client_of(ipp)

    for _ in range(3):
        client.state().charge

    assert len(ipp.logins()) == 1


def test_a_session_ipp_turned_down_is_replaced_in_the_same_cycle(ipp):
    """UC7-R2: the agent logs in again once and still reads the charge in that cycle."""
    client = client_of(ipp)
    client.state().charge
    ipp.expire_sessions()
    ipp.node()["UPS.PowerSummary.RemainingCapacity"] = 64

    assert client.state().charge == 64
    assert len(ipp.logins()) == 2


def test_a_session_turned_down_with_an_http_error_is_replaced_too(ipp):
    """UC7-R2: however IPP says no to the session, one new login follows."""
    client = client_of(ipp)
    client.state().charge
    ipp.expire_sessions()
    ipp.stale_answer = 403

    assert client.state().charge == 100
    assert len(ipp.logins()) == 2


def test_a_read_that_fails_after_a_new_login_is_not_tried_a_third_time(ipp):
    """UC7-R3: one new login per cycle; what still fails then is reported."""
    client = client_of(ipp)
    client.state().charge
    ipp.broken["getNodeData"] = 500

    with pytest.raises(IppError):
        client.state().charge

    assert len(ipp.logins()) == 2


def test_the_lowest_charge_of_several_ups_is_reported(ipp):
    """UC7-R2: with more UPS the one that is worst off is what counts."""
    ipp.add_ups("GA10R99999", 42)

    assert client_of(ipp).state().charge == 42


def test_a_power_source_that_is_not_a_ups_does_not_count(ipp):
    """UC7-R2: only nodes with UPS among their tags are UPS."""
    ipp.add_ups("PDU0001", 3, tag="DEV,PDU,PWS")

    assert client_of(ipp).state().charge == 100


def test_the_recorded_ups_has_ac(ipp):
    """UC7-R11: what IPP 1.73 reported for the UPS while it was on the mains."""
    assert client_of(ipp).state().ac_present == 1


def test_a_ups_without_ac_is_told(ipp):
    """UC7-R11: ups.ac_present is ACPresent of the UPS, the charge stays what it is."""
    ipp.node()[AC_PRESENT] = 0

    assert client_of(ipp).state() == (100, 0)


def test_one_of_several_ups_without_ac_is_enough(ipp):
    """UC7-R11: the charge and the AC may be worst at two different UPS."""
    ipp.add_ups("GA10R99999", 42)
    ipp.node()[AC_PRESENT] = 0

    assert client_of(ipp).state() == (42, 0)


@pytest.mark.parametrize("value", [None, "1", True, 2])
def test_an_ac_that_is_not_0_or_1_is_an_error(ipp, value):
    """UC7-R11: without knowing the AC nothing is said about it."""
    if value is None:
        del ipp.node()[AC_PRESENT]
    else:
        ipp.node()[AC_PRESENT] = value

    with pytest.raises(IppError, match=f"{NODE_ID}.*ACPresent"):
        client_of(ipp).state()


def test_the_ac_is_read_with_the_charge(ipp):
    """UC7-R11: one read of the nodes serves both values."""
    client_of(ipp).state()

    assert [action for action, _ in ipp.requests].count("loadNodeData") == 1


def test_an_ipp_that_is_not_there_is_an_error():
    """UC7-R3: nothing listens where IPP should be."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    # Windows retries a refused connection for two seconds before it gives up.
    client = IppClient(UpsConfig(enabled=True, url=f"http://127.0.0.1:{port}",
                                 password=PASSWORD), timeout=0.5)

    with pytest.raises(IppError, match="cannot be reached"):
        client.state().charge


def test_an_ipp_that_does_not_answer_in_time_is_an_error(ipp):
    """UC7-R3: a hanging IPP holds up the cycle of the turbines no longer than the
    timeout of one request."""
    ipp.delay = 1

    with pytest.raises(IppError):
        client_of(ipp, timeout=0.2).state().charge


def test_a_rejected_login_is_an_error(ipp):
    """UC7-R3: a wrong password is said so, not taken for a missing UPS."""
    with pytest.raises(IppError, match="login"):
        client_of(ipp, password="wrong").state().charge


def test_an_answer_that_is_not_json_is_an_error(ipp):
    """UC7-R3: an answer in an unexpected shape."""
    ipp.broken["loadNodeData"] = "<html>Service Unavailable</html>"

    with pytest.raises(IppError, match="loadNodeData"):
        client_of(ipp).state().charge


def test_an_answer_without_the_charge_is_an_error(ipp):
    """UC7-R3: an answer in an unexpected shape, as JSON."""
    del ipp.node()["UPS.PowerSummary.RemainingCapacity"]

    with pytest.raises(IppError, match="RemainingCapacity"):
        client_of(ipp).state().charge


def test_a_charge_that_is_not_a_number_is_an_error(ipp):
    ipp.node()["UPS.PowerSummary.RemainingCapacity"] = "100"

    with pytest.raises(IppError, match="RemainingCapacity"):
        client_of(ipp).state().charge


def test_an_http_error_is_an_error(ipp):
    ipp.broken["getNodeData"] = 500

    with pytest.raises(IppError):
        client_of(ipp).state().charge


def test_an_ipp_without_a_ups_is_an_error(ipp):
    """UC7-R3: nothing to read the charge of."""
    ipp.node_list["data"] = []

    with pytest.raises(IppError, match="no UPS"):
        client_of(ipp).state().charge


def test_a_ups_ipp_lost_the_communication_with_is_an_error(ipp):
    """UC7-R3: the value IPP still holds is the last it heard, not the charge now."""
    ipp.node()["System.CommunicationLost"] = 1

    with pytest.raises(IppError, match="communication"):
        client_of(ipp).state().charge


def test_a_lost_communication_keeps_the_session(ipp):
    """UC7-R2: the session is fine, it is the UPS IPP cannot reach; no new login."""
    client = client_of(ipp)
    client.state().charge
    ipp.node()["System.CommunicationLost"] = 1

    with pytest.raises(IppError):
        client.state().charge

    assert len(ipp.logins()) == 1


def test_the_charge_is_read_again_once_the_cause_is_gone(ipp):
    """UC7-R3: the next cycle after the fault reads the charge without a restart."""
    client = client_of(ipp)
    ipp.broken["loginUser"] = 500
    with pytest.raises(IppError):
        client.state().charge

    del ipp.broken["loginUser"]

    assert client.state().charge == 100


def test_the_certificate_of_ipp_is_not_checked():
    """UC7-R2: IPP serves a self-signed certificate of its own."""
    context = IppClient(UpsConfig(enabled=True, password=PASSWORD)).ssl_context

    assert context.verify_mode == ssl.CERT_NONE
    assert context.check_hostname is False


def test_an_ipp_that_stops_answering_is_not_logged_into_again(ipp):
    """UC7-R3: when IPP does not answer, a new login would only wait the same way
    and hold up the cycle of the turbines a second time."""
    client = client_of(ipp, timeout=0.2)
    client.state().charge
    ipp.hang = {"getNodeData", "queryLoginChallenge"}

    with pytest.raises(IppError, match="cannot be reached"):
        client.state().charge

    assert [action for action, _ in ipp.requests[4:]] == ["getNodeData"]


def test_the_session_survives_an_ipp_that_was_away(ipp):
    """UC7-R2: once IPP answers again, the kept session is used without a new login."""
    client = client_of(ipp, timeout=0.2)
    client.state().charge
    ipp.hang = {"getNodeData"}
    with pytest.raises(IppError):
        client.state().charge

    ipp.hang = set()

    assert client.state().charge == 100
    assert len(ipp.logins()) == 1


def test_the_session_goes_in_a_cookie_as_well(ipp):
    """UC7-R2: IPP 1.73 on the server closed the connection of every data request
    that carried the session only in the form."""
    client_of(ipp).state().charge

    reads = [form for action, form in ipp.requests
             if action in ("getNodeData", "loadNodeData")]
    assert len(reads) == 2
    assert all(form["_cookie"] == form["sessionID"] and form["_cookie"] in ipp.sessions
               for form in reads)


def test_the_login_goes_without_a_cookie(ipp):
    """UC7-R2: the login is what gives the session; it worked on the server without."""
    client_of(ipp).state().charge

    logins = [form for action, form in ipp.requests
              if action in ("queryLoginChallenge", "loginUser")]
    assert [form["_cookie"] for form in logins] == [None, None]


def test_a_request_ipp_closes_unanswered_on_a_kept_session_logs_in_again(ipp):
    """UC7-R2: a closed connection after the request got there is IPP turning down the
    session, not an IPP that is away, so one new login follows in the same cycle."""
    client = client_of(ipp)
    client.state().charge
    ipp.expire_sessions()
    assert ipp.stale_answer is DROP

    assert client.state().charge == 100
    assert len(ipp.logins()) == 2


def test_a_session_turned_down_with_an_empty_answer_is_replaced_too(ipp):
    """UC7-R2: however else IPP says no to the session, one new login follows."""
    client = client_of(ipp)
    client.state().charge
    ipp.expire_sessions()
    ipp.stale_answer = {"data": [], "nodeData": {}}

    assert client.state().charge == 100
    assert len(ipp.logins()) == 2


def test_a_request_ipp_closes_unanswered_says_so(ipp):
    """UC7-R3: the text tells an IPP that turned a request down from one that is away."""
    ipp.broken["loadNodeData"] = DROP

    with pytest.raises(IppError, match="closed the connection without answering loadNodeData"):
        client_of(ipp).state().charge


def test_a_proxy_of_the_system_is_not_used(ipp, monkeypatch):
    """UC7-R2: IPP answers on the server itself; a proxy set for the machine, which
    would not know localhost, must not stand between them."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    for name in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
        monkeypatch.setenv(name, f"http://127.0.0.1:{port}")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)

    assert client_of(ipp, timeout=0.5).state().charge == 100


def test_the_charge_is_read_over_tls_behind_a_self_signed_certificate(ipp_over_tls):
    """UC7-R2: IPP serves HTTPS with a certificate of its own, which is not checked."""
    assert ipp_over_tls.url.startswith("https://")

    assert client_of(ipp_over_tls).state().charge == 100


def on_localhost(ipp):
    """The address of the faked IPP by name: it listens on IPv4 only, like IPP 1.73 on
    0.0.0.0."""
    return ipp.url.replace("127.0.0.1", "localhost")


@pytest.fixture
def ipv6_first(monkeypatch):
    """Resolve names the way the server did, with the IPv6 address first; this machine
    may list 127.0.0.1 first, and then the wait for ::1 would not show."""
    resolve = socket.getaddrinfo

    def reordered(*args, **kwargs):
        return sorted(resolve(*args, **kwargs), key=lambda info: info[0] != socket.AF_INET6)

    monkeypatch.setattr(socket, "getaddrinfo", reordered)


def test_the_server_order_is_what_the_tests_see(ipv6_first):
    """The tests below are only meaningful with ::1 first."""
    assert socket.getaddrinfo("localhost", 4680)[0][0] == socket.AF_INET6


@pytest.mark.usefixtures("ipv6_first")
def test_localhost_is_reached_over_ipv4_without_a_wait(ipp):
    """UC7-R2: each request waited two seconds on the server for ::1 to be refused
    before 127.0.0.1 was tried; one cycle of four requests took eight seconds."""
    client = IppClient(UpsConfig(enabled=True, url=on_localhost(ipp), password=PASSWORD))

    started = time.monotonic()
    assert client.state().charge == 100

    assert time.monotonic() - started < 1


@pytest.mark.usefixtures("ipv6_first")
def test_localhost_is_reached_over_ipv4_with_tls_too(ipp_over_tls):
    client = IppClient(UpsConfig(enabled=True, url=on_localhost(ipp_over_tls),
                                 password=PASSWORD))

    started = time.monotonic()
    assert client.state().charge == 100

    assert time.monotonic() - started < 1
