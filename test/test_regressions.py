import pytest

import pych9329.chip_command as chip_command
import pych9329.exceptions as exceptions
import pych9329.frame_utils as frame_utils
import pych9329.keyboard as keyboard
from pych9329.chip_command import ChipParameter


class FakeSerial:
    def __init__(self, read_data: bytes = b""):
        self.read_data = read_data
        self.written = []

    def readall(self) -> bytes:
        return self.read_data

    def write(self, data: bytes) -> None:
        self.written.append(data)

    def flush(self) -> None:
        pass


def create_info_reply(usb_status: int) -> bytes:
    data = bytes([0x30, usb_status, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00])
    frame = frame_utils.DataFrame(b"\x57\xab", b"\x00", b"\x81", b"\x08", data)
    return frame.create_frame()


class TestUsbConnectStatus:
    def test_disconnected_usb_status(self):
        serial_object = FakeSerial(create_info_reply(0x00))
        result, status = keyboard.receive_indicator_status(serial_object)
        assert result is True
        assert status["usb_connect_status"] is False

    def test_connected_usb_status(self):
        serial_object = FakeSerial(create_info_reply(0x01))
        result, status = keyboard.receive_indicator_status(serial_object)
        assert result is True
        assert status["usb_connect_status"] is True


class TestParseFrame:
    @staticmethod
    def create_data_frame(data: bytes = b"") -> frame_utils.DataFrame:
        data_frame = frame_utils.DataFrame(b"\x57\xab", b"\x00", b"\x82", b"", b"")
        data_frame.set_data(data)
        return data_frame

    def test_accepts_valid_frame(self):
        frame = self.create_data_frame(b"\x00\x01")
        data_frame = self.create_data_frame()
        assert data_frame.parse_frame(frame.create_frame()) is True
        assert data_frame.get_data() == b"\x00\x01"

    def test_rejects_corrupt_header(self):
        data_frame = self.create_data_frame()
        assert data_frame.parse_frame(b"\xde\xad\xbe\xef\x01\xff\x00") is False

    def test_rejects_bad_checksum(self):
        frame = self.create_data_frame(b"\x00")
        packet = bytearray(frame.create_frame())
        packet[-1] ^= 0x01
        data_frame = self.create_data_frame()
        assert data_frame.parse_frame(bytes(packet)) is False

    def test_rejects_truncated_frame(self):
        frame = self.create_data_frame(b"\x00")
        data_frame = self.create_data_frame()
        assert data_frame.parse_frame(frame.create_frame()[:-1]) is False


class TestChipParameterLayout:
    def test_factory_default_layout(self, shared_datadir):
        packet = (shared_datadir / "get_parameters_read_packet.bin").read_bytes()
        parameters = ChipParameter.from_buffer(packet[5:55])
        assert parameters.get("keyboard_auto_enter_flag") == 0
        assert parameters.get("keyboard_enter_data_1") == b"\r\x00\x00\x00"
        assert parameters.get("keyboard_filtering_start") == b"\x00\x00\x00\x00"
        assert parameters.get("keyboard_filtering_end") == b"\x00\x00\x00\x00"
        assert parameters.get("usb_string_descriptor_flag") == b"\x00"
        assert parameters.get("keyboard_fast_upload_flag") == 0
        assert len(parameters.buffer) == 50

    def test_modified_flags_are_packed_at_correct_offsets(self, shared_datadir):
        packet = (shared_datadir / "get_parameters_read_packet.bin").read_bytes()
        parameters = ChipParameter.from_buffer(packet[5:55])
        parameters.set("keyboard_auto_enter_flag", 1)
        parameters.set("keyboard_fast_upload_flag", 1)
        parameters.buffer_flush()
        assert len(parameters.buffer) == 50
        assert parameters.buffer[19] == 0x01
        assert parameters.buffer[20:24] == b"\r\x00\x00\x00"
        assert parameters.buffer[37] == 0x01


class TestInputValidation:
    def test_invalid_modifier_raises_proper_exception(self):
        with pytest.raises(exceptions.InvalidModifierKey):
            keyboard.send_general_data(FakeSerial(), modifiers=["invalid"])

    def test_invalid_key_raises_proper_exception(self):
        with pytest.raises(exceptions.InvalidKey):
            keyboard.press(FakeSerial(), "invalid")

    def test_too_many_keys_raises_proper_exception(self):
        with pytest.raises(exceptions.TooManyKeys):
            keyboard.trigger(FakeSerial(), list("abcdefg"))

    def test_invalid_string_length_raises_proper_exception(self):
        with pytest.raises(exceptions.InvalidStringLength):
            chip_command.set_usb_string_info(
                FakeSerial(),
                chip_command.USBStringSubCommand.MANUFACTURER.value,
                "x" * 24,
            )

    def test_trigger_without_modifiers(self):
        serial_object = FakeSerial()
        keyboard.trigger(serial_object, ["a"])
        assert len(serial_object.written) == 1
        expected_frame = frame_utils.DataFrame(b"\x57\xab", b"\x00", b"\x02", b"", b"")
        expected_frame.set_data(b"\x00\x00\x04\x00\x00\x00\x00\x00")
        assert serial_object.written[0] == expected_frame.create_frame()
