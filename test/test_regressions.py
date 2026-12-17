import pytest

import pych9329.chip_command as chip_command
import pych9329.exceptions as exceptions
import pych9329.frame_utils as frame_utils
import pych9329.keyboard as keyboard
import pych9329.mouse as mouse
from pych9329.chip_command import ChipParameter


class FakeSerial:
    def __init__(self, read_data: bytes = b""):
        self.read_data = read_data
        self.written = []
        self.flush_count = 0

    def readall(self) -> bytes:
        return self.read_data

    def write(self, data: bytes) -> None:
        self.written.append(data)

    def flush(self) -> None:
        self.flush_count += 1


class CommandSerial(FakeSerial):
    def __init__(self, read_data: bytes = b"", readall_data: bytes = b""):
        super().__init__(read_data)
        self.readall_data = readall_data

    def readall(self) -> bytes:
        data = self.readall_data
        self.readall_data = b""
        return data

    def read(self, length: int) -> bytes:
        return self.read_data[:length]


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

    def test_wrong_reply_command_is_rejected(self):
        reply = frame_utils.DataFrame(
            b"\x57\xab", b"\x00", b"\x82", b"\x01", b"\x00"
        ).create_frame()
        result, status = keyboard.receive_indicator_status(FakeSerial(reply))
        assert result is False
        assert status["usb_connect_status"] is False

    def test_short_reply_data_is_rejected(self):
        data = b"\x30\x01"
        frame = frame_utils.DataFrame(b"\x57\xab", b"\x00", b"\x81", b"\x02", data)
        result, status = keyboard.receive_indicator_status(
            FakeSerial(frame.create_frame())
        )
        assert result is False
        assert status["usb_connect_status"] is False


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


class TestChipCommandReplies:
    def test_get_parameters_clears_stale_reply(self, shared_datadir):
        packet = (shared_datadir / "get_parameters_read_packet.bin").read_bytes()
        stale = frame_utils.DataFrame(
            b"\x57\xab", b"\x00", b"\x82", b"\x01", b"\x00"
        ).create_frame()
        serial_object = CommandSerial(read_data=packet, readall_data=stale)
        parameters = chip_command.get_chip_parameters(serial_object)
        assert serial_object.readall_data == b""
        assert parameters.get("serial_baud_rate") == 9600

    def test_get_parameters_rejects_unexpected_command(self, shared_datadir):
        packet = (shared_datadir / "get_parameters_read_packet.bin").read_bytes()
        frame = frame_utils.DataFrame(b"\x57\xab", b"\x00", b"\x89", b"", b"")
        frame.set_data(packet[5:55])
        serial_object = CommandSerial(read_data=frame.create_frame())
        with pytest.raises(exceptions.ProtocolError):
            chip_command.get_chip_parameters(serial_object)

    def test_set_parameters_ignores_stale_success_reply(self, shared_datadir):
        packet = (shared_datadir / "get_parameters_read_packet.bin").read_bytes()
        stale = frame_utils.DataFrame(
            b"\x57\xab", b"\x00", b"\x82", b"\x01", b"\x00"
        ).create_frame()
        parameters = ChipParameter.from_buffer(packet[5:55])
        serial_object = CommandSerial(read_data=stale)
        assert chip_command.set_chip_parameters(serial_object, parameters) is False


class TestMouse:
    def test_absolute_data_matches_datasheet_example(self):
        serial_object = FakeSerial()
        mouse.send_absolute_data(serial_object, 100, 100, x_max=1280, y_max=768)
        assert serial_object.written[0] == bytes.fromhex(
            "57 AB 00 04 07 02 00 40 01 15 02 00 67"
        )
        assert serial_object.flush_count == 1

    def test_relative_data_matches_datasheet_example(self):
        serial_object = FakeSerial()
        mouse.press(serial_object, "left")
        assert serial_object.written[0] == bytes.fromhex(
            "57 AB 00 05 05 01 01 00 00 00 0E"
        )
        assert serial_object.flush_count == 1

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"x_max": 0, "y_max": 1080},
            {"x_max": 1920, "y_max": 0},
            {"x_max": 4097, "y_max": 1080},
        ],
    )
    def test_absolute_data_rejects_invalid_maximum(self, kwargs):
        with pytest.raises(exceptions.InvalidCoordinateValue):
            mouse.send_absolute_data(FakeSerial(), 10, 10, **kwargs)

    @pytest.mark.parametrize(
        "x, y, kwargs",
        [
            (-1, 10, {}),
            (1921, 10, {}),
            (10, -1, {}),
            (10, 1081, {}),
        ],
    )
    def test_absolute_data_rejects_out_of_range_coordinates(self, x, y, kwargs):
        with pytest.raises(exceptions.InvalidCoordinateValue):
            mouse.send_absolute_data(FakeSerial(), x, y, **kwargs)

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"x": 128, "y": 0, "wheel_value": 0},
            {"x": -129, "y": 0, "wheel_value": 0},
            {"x": 0, "y": 128, "wheel_value": 0},
            {"x": 0, "y": -129, "wheel_value": 0},
            {"x": 0, "y": 0, "wheel_value": 128},
            {"x": 0, "y": 0, "wheel_value": -129},
        ],
    )
    def test_relative_data_rejects_out_of_range_values(self, kwargs):
        with pytest.raises(
            (exceptions.InvalidCoordinateValue, exceptions.InvalidWheelValue)
        ):
            mouse.send_relative_data(FakeSerial(), **kwargs)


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

    def test_press_accepts_tuple_modifiers(self):
        serial_object = FakeSerial()
        keyboard.press(serial_object, "a", ("shift",))
        expected_frame = frame_utils.DataFrame(b"\x57\xab", b"\x00", b"\x02", b"", b"")
        expected_frame.set_data(b"\x02\x00\x04\x00\x00\x00\x00\x00")
        assert serial_object.written[0] == expected_frame.create_frame()
