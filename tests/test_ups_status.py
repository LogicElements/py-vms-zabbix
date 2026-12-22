"""Tests of reading the charge of the UPS from status.json of IPP 2.0 (UC7-R8, UC7-R9,
UC7-R11).

The sample in tests/data/ipp/status.json is what IPP 2.0 wrote on a server, with the
address and the serial number of the UPS made up.
"""

import copy
import json
from pathlib import Path

import pytest
import win32con
import win32file

from zabbixvms.config import UpsConfig
from zabbixvms.ups import (STATUS_MAX_AGE, CommunicationLost, IppClient, IppError,
                           IppStatusFile, ups_reader)

SAMPLE = json.loads((Path(__file__).resolve().parent / "data" / "ipp" / "status.json")
                    .read_text(encoding="utf-8"))
DEVICE_ID = "1E00000001"
WRITTEN = SAMPLE["time"] / 1000
CHARGE = "UPS.PowerSummary.RemainingCapacity"
AC_PRESENT = "UPS.PowerSummary.PresentStatus.ACPresent"


class Status:
    """status.json on disk, the way IPP 2.0 leaves it, and a reader of it."""

    def __init__(self, path: Path):
        self.path = path
        self.content = copy.deepcopy(SAMPLE)
        self.now = WRITTEN + 10
        self.pauses = []
        # Texts the file holds at the reads that come, before it holds the content.
        self.torn = []

    def device(self, device_id=DEVICE_ID):
        return self.content["devices"][device_id]

    def write(self, text=None):
        self.path.write_text(json.dumps(self.content) if text is None else text,
                             encoding="utf-8")

    def sleep(self, seconds):
        # IPP finishes writing the file while the reader waits.
        self.pauses.append(seconds)
        self.write(self.torn.pop(0) if self.torn else None)

    def charge(self):
        return self.state().charge

    def state(self):
        self.write(self.torn.pop(0) if self.torn else None)
        reader = IppStatusFile(UpsConfig(enabled=True, url=str(self.path)),
                               clock=lambda: self.now, sleep=self.sleep)
        return reader.state()


@pytest.fixture
def status(tmp_path):
    return Status(tmp_path / "status.json")


def lock(path):
    """Opens the file for writing and lets nobody else in, until the handle is closed."""
    return win32file.CreateFile(str(path), win32con.GENERIC_WRITE, 0, None,
                                win32con.OPEN_EXISTING, 0, None)


def test_the_charge_is_the_remaining_capacity_in_the_file(status):
    """UC7-R8: ups.charge is UPS.PowerSummary.RemainingCapacity of the file."""
    status.device()[CHARGE] = 87

    assert status.charge() == 87


def test_the_sample_ups_is_fully_charged(status):
    """What IPP 2.0 wrote for the UPS on the network when the sample was taken."""
    assert status.charge() == 100


def test_the_lowest_charge_of_several_ups_is_reported(status):
    """UC7-R8: with more UPS the one worst off counts."""
    second = copy.deepcopy(status.device())
    second[CHARGE] = 42
    status.content["devices"]["1E00000002"] = second

    assert status.charge() == 42


def test_a_device_without_ups_keys_does_not_count(status):
    """UC7-R8: only devices with a key starting UPS. are UPS."""
    status.content["devices"]["pdu"] = {"System.Name": "ePDU", "System.CommunicationLost": 1,
                                        "PDU.Outlet[1].Current": 2}

    assert status.charge() == 100


def test_the_file_is_read_afresh_every_cycle(status):
    """UC7-R8: nothing of the file is kept between cycles."""
    reader = IppStatusFile(UpsConfig(enabled=True, url=str(status.path)),
                           clock=lambda: status.now)
    status.write()
    assert reader.state().charge == 100

    status.device()[CHARGE] = 61
    status.write()

    assert reader.state().charge == 61


def test_a_file_that_is_not_there_is_an_error(tmp_path):
    """UC7-R9: a missing file is an error that names the file."""
    path = tmp_path / "chybi.json"
    pauses = []
    reader = IppStatusFile(UpsConfig(enabled=True, url=str(path)), sleep=pauses.append)

    with pytest.raises(IppError, match="chybi.json"):
        reader.state().charge
    assert not pauses


def test_a_file_torn_by_writing_is_read_once_more(status):
    """UC7-R9: IPP caught in the middle of writing the file is no error."""
    status.torn = ['{"devices": {"1E00']

    assert status.charge() == 100
    assert len(status.pauses) == 1


def test_an_empty_file_is_read_once_more_too(status):
    status.torn = [""]

    assert status.charge() == 100


def test_a_file_locked_by_writing_is_read_once_more(status):
    """UC7-R9: IPP holding the file open while it writes it is no error."""
    status.write()
    handle = lock(status.path)
    pauses = []

    def sleep(seconds):
        pauses.append(seconds)
        handle.Close()

    reader = IppStatusFile(UpsConfig(enabled=True, url=str(status.path)),
                           clock=lambda: status.now, sleep=sleep)
    try:
        assert reader.state().charge == 100
    finally:
        handle.Close()
    assert len(pauses) == 1


def test_a_file_that_stays_locked_is_an_error(status):
    """UC7-R9: a file denied at the second read too is an error that names it."""
    status.write()
    pauses = []
    reader = IppStatusFile(UpsConfig(enabled=True, url=str(status.path)),
                           clock=lambda: status.now, sleep=pauses.append)
    handle = lock(status.path)
    try:
        with pytest.raises(IppError, match="status.json cannot be read: Permission denied"):
            reader.state().charge
    finally:
        handle.Close()
    assert len(pauses) == 1


def test_a_file_that_stays_broken_is_an_error(status):
    """UC7-R9: what is no JSON object at the second read either is an error."""
    status.torn = ["not json", "not json"]

    with pytest.raises(IppError, match="status.json"):
        status.charge()
    assert len(status.pauses) == 1


def test_json_that_is_no_object_is_an_error(status):
    status.torn = ["[1, 2]", "[1, 2]"]

    with pytest.raises(IppError, match="JSON object"):
        status.charge()


@pytest.mark.parametrize("written", [None, "1797262247190", True])
def test_a_file_without_a_number_in_time_is_an_error(status, written):
    """UC7-R9: the age of the file must be known."""
    if written is None:
        del status.content["time"]
    else:
        status.content["time"] = written

    with pytest.raises(IppError, match="time"):
        status.charge()


def test_a_file_just_under_five_minutes_old_is_read(status):
    """UC7-R9: time is milliseconds since 1970 UTC; five minutes old is still fresh."""
    status.now = WRITTEN + STATUS_MAX_AGE

    assert status.charge() == 100


def test_a_file_over_five_minutes_old_is_an_error(status):
    """UC7-R9: a file IPP stopped writing keeps a charge that is no longer true."""
    status.now = WRITTEN + STATUS_MAX_AGE + 1

    with pytest.raises(IppError, match="status.json was written 301 s ago"):
        status.charge()


def test_a_file_without_a_ups_is_an_error(status):
    """UC7-R9: no UPS among the devices."""
    status.content["devices"] = {"pdu": {"PDU.Outlet[1].Current": 2}}

    with pytest.raises(IppError, match="no UPS"):
        status.charge()


def test_a_file_without_devices_is_an_error(status):
    del status.content["devices"]

    with pytest.raises(IppError, match="devices"):
        status.charge()


@pytest.mark.parametrize("charge", [None, "100", True])
def test_a_ups_without_a_number_in_the_charge_is_an_error(status, charge):
    """UC7-R9: a UPS whose charge is not a number."""
    if charge is None:
        del status.device()[CHARGE]
    else:
        status.device()[CHARGE] = charge

    with pytest.raises(IppError, match=CHARGE):
        status.charge()


def test_the_sample_ups_has_ac(status):
    """UC7-R11: what IPP 2.0 wrote while the UPS was on the mains."""
    assert status.state().ac_present == 1


def test_a_ups_without_ac_is_told(status):
    """UC7-R11: ups.ac_present is ACPresent of the file, the charge stays what it is."""
    status.device()[AC_PRESENT] = 0

    assert status.state() == (100, 0)


def test_one_of_several_ups_without_ac_is_enough(status):
    """UC7-R11: the charge and the AC may be worst at two different UPS."""
    second = copy.deepcopy(status.device())
    second[CHARGE] = 42
    status.content["devices"]["1E00000002"] = second
    status.device()[AC_PRESENT] = 0

    assert status.state() == (42, 0)


@pytest.mark.parametrize("value", [None, "1", True, 2])
def test_an_ac_that_is_not_0_or_1_is_an_error(status, value):
    """UC7-R11: without knowing the AC nothing is said about it."""
    if value is None:
        del status.device()[AC_PRESENT]
    else:
        status.device()[AC_PRESENT] = value

    with pytest.raises(IppError, match=f"status.json.*{DEVICE_ID}.*ACPresent"):
        status.state()


def test_a_ups_ipp_lost_the_communication_with_is_an_error(status):
    """UC7-R9: System.CommunicationLost 1 makes the charge in the file stale."""
    status.device()["System.CommunicationLost"] = 1

    with pytest.raises(CommunicationLost, match=DEVICE_ID):
        status.charge()


def test_every_error_names_the_file(status):
    """UC7-R9: the text of the error carries the path of the file."""
    status.device()["System.CommunicationLost"] = 1

    with pytest.raises(IppError) as raised:
        status.charge()

    assert str(status.path) in str(raised.value)


def test_the_charge_is_read_again_once_the_cause_is_gone(status):
    """UC7-R3 for the file: the next cycle reads it without a restart."""
    status.now = WRITTEN + STATUS_MAX_AGE + 60
    with pytest.raises(IppError):
        status.charge()

    status.now = WRITTEN + 5

    assert status.charge() == 100


@pytest.mark.parametrize("url", ["https://localhost:4680", "http://127.0.0.1:4679",
                                 "HTTPS://LOCALHOST:4680", " https://localhost:4680"])
def test_a_web_address_is_read_from_the_web_interface(url):
    """UC7-R8: http:// and https:// in any case go to IPP 1.x."""
    assert isinstance(ups_reader(UpsConfig(enabled=True, url=url)), IppClient)


@pytest.mark.parametrize("url", [
    r"C:\Program Files\Eaton\Intelligent Power Protector\data\status.json",
    "C:/Program Files/Eaton/Intelligent Power Protector/data/status.json",
    "status.json",
])
def test_anything_else_is_the_path_of_the_file(url):
    """UC7-R8: what is no web address is the path of status.json of IPP 2.0."""
    assert isinstance(ups_reader(UpsConfig(enabled=True, url=url)), IppStatusFile)
