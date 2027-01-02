"""Pydantic request bodies for the cockpit REST API."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

from nebi.domains.audio import AudioController
from nebi.latch import PostureAnswer


class _Body(BaseModel):
    # json.loads accepts NaN/Infinity; never let them reach the robot (motion, zoom, exposure, ...)
    model_config = ConfigDict(allow_inf_nan=False)


# The messages to the robot keep most of their numbers in 32 bits that cannot be negative, a few in 64. A number outside is refused
# here with a 422: the library would raise a ValueError when it builds the message, and the route would answer a bare 500.
UINT32_MAX = 2**32 - 1
UInt32 = Annotated[int, Field(ge=0, le=UINT32_MAX)]
UInt64 = Annotated[int, Field(ge=0, le=2**64 - 1)]
FLOAT32_MAX = (2 - 2**-23) * 2.0**127

# Fields of several bodies, described once.
BleAddress = Annotated[str, Field(description="The robot's Bluetooth address. Empty: the first robot found.")]
CountryCode = Annotated[str, Field(description="Two letters, sent to the robot over Bluetooth for its Wi-Fi.")]
ButtonWait = Annotated[float, Field(description="How many seconds to wait for somebody to hold the robot's button.")]
WifiSecurity = Annotated[
    UInt32, Field(description="The network's security, as `/api/system/wifi/scan` gives it. 0 is an open network.")
]


class ConnectionSwitchBody(_Body):
    mode: str = Field(
        default="simulator",
        description="The older name of `flow`, used when that one is not given. `robot` chooses the flow from `host` and "
        "the ports.",
    )
    flow: str | None = Field(
        default=None,
        description="`lan_sta` (your Wi-Fi), `softap` (the robot's hotspot), `usb_ncm` (a USB-C cable), `ble_bootstrap` "
        "(Bluetooth, then the hotspot), `auto` (what a search finds) or `simulator`.",
    )
    host: str = Field(
        default="",
        description="The robot's address. Empty: the usual one of the flow or, with `lan_sta`, a search on the network.",
    )
    ucp_port: int = Field(
        default=9007,
        description="The ports only count with the mode `robot` and a `host`: one that is not the robot's connects "
        "straight there, for a simulator or a port that is forwarded.",
    )
    config_port: int = 8010
    media_port: int = 8084
    ota_port: int = 8088
    bind_interface: str = Field(default="", description="The network interface to go through. Empty: nebi chooses.")
    ble_address: BleAddress = ""
    country_code: CountryCode = "US"
    join_wifi: bool = Field(default=False, description="With `ble_bootstrap`: have this computer join the robot's hotspot.")
    wait_for_button_sec: ButtonWait = 25.0
    auto_reconnect: bool = Field(default=True, description="Connect again when the link drops.")
    posture: Literal["seated", "standing"] | None = Field(
        default=None,
        description="Whether the robot is `seated` or `standing` now, as the person who connects says. The first heartbeat of "
        "the new session then carries it as bit 59 (seated is 1, standing is 0), and nebi saves it as the last value that it "
        "sent to this robot. Not given: the first heartbeat carries what the latch gave, and the answer has a warning. Nothing "
        "infers it. `GET /api/connection/latch` says what the latch holds.",
    )

    @property
    def posture_answer(self) -> PostureAnswer | None:
        """`posture`, as the library takes it."""
        return None if self.posture is None else PostureAnswer(self.posture)


class DiscoveryScanBody(_Body):
    include_ble: bool = True
    include_lan: bool = True
    deep_lan_scan: bool = Field(
        default=False, description="Try every address of the network, not only those that this computer knows."
    )
    timeout: float = Field(default=1.8, description="The most that a search waits for an answer, in seconds.")


class BleBootstrapBody(_Body):
    ble_address: BleAddress = ""
    country_code: CountryCode = "US"
    wait_for_button_sec: ButtonWait = 25.0
    use_simulator_ble: bool = Field(default=False, description="Pair with the simulator.")


class BleProvisionHomeWifiBody(_Body):
    ssid: str = Field(description="The name of your Wi-Fi network.")
    password: str = ""
    security: int | None = Field(
        default=None,
        description="The network's security, as `/api/system/wifi/scan` gives it. 0 is an open network. When it is not "
        "given, the password decides.",
    )
    ble_address: BleAddress = ""
    country_code: CountryCode = "US"
    interface: str = Field(default="", description="This computer's Wi-Fi interface. Empty: nebi chooses.")
    switch_os_wifi: bool = Field(
        default=True,
        description="Let this computer join the robot's hotspot for the time it takes, then come back to your Wi-Fi.",
    )
    wait_for_button_sec: ButtonWait = 35.0
    timeout_sec: int = Field(default=30, description="How many seconds the robot may take to join.")
    use_simulator_ble: bool = Field(default=False, description="Use the simulator.")


class SimPairingButtonBody(_Body):
    reset: bool = Field(default=False, description="Forget what was allowed, instead of holding the button.")
    require_button: bool = Field(default=True, description="With `reset`: the next pairing needs the button.")


class SimLinkDropBody(_Body):
    duration_sec: float = 4.2


class JumpBody(_Body):
    height: float = Field(default=0.8, description="Ignored: the jump command carries no height.")
    confirm: bool = Field(default=False, description="Has to be true: the robot moves at once.")


class FlipBody(_Body):
    direction: int = Field(default=2, ge=1, le=4, description="1 to the front, 2 to the back, 3 to the left, 4 to the right.")
    confirm: bool = Field(default=False, description="Has to be true: the robot moves at once.")


class SpeedGearBody(_Body):
    gear: int = Field(default=2, ge=1, le=3, description="1 is soft and 3 is sport, and both are refused. 2 is standard.")


class MissionBody(_Body):
    mission_id: UInt32 = Field(description="1 camera, 2 game, 3 pet, 4 self-calibration, 10 QA, 11 RL.")
    sub_mode: UInt32 = Field(default=0, description="Depends on the mission. For the camera: 0 Manual, 1 Spotlight, 6 ego.")


class ZoomBody(_Body):
    zoom_x: float = 1.0


class EisBody(_Body):
    enabled: bool = True
    level: UInt32 = Field(default=1, description="1 is standard, 2 enhanced.")


class ToggleBody(_Body):
    enabled: bool = True


class ProfileBody(_Body):
    profile_id: UInt32 = Field(description="The `id` of one of the `camera_profiles` in `/api/catalog`.")


class ProExposureBody(_Body):
    pro_mode: bool = Field(default=True, description="False gives everything back to the camera.")
    shutter_ns: UInt64 = Field(default=0, description="The exposure time in nanoseconds. 0 leaves it to the camera.")
    iso: UInt32 = Field(default=0, description="0 leaves it to the camera.")
    wb_kelvin: UInt32 = Field(default=5500, description="The white balance. 0 leaves it to the camera.")
    ev_compensation: float = 0.0

    @field_validator("ev_compensation")
    @classmethod
    def _ev_compensation_fits_in_the_message(cls, ev: float) -> float:
        """The message has 32 bits for it, where a larger number becomes infinity."""
        if abs(ev) > FLOAT32_MAX:
            raise ValueError("too large to be sent")
        return ev


class StreamConfigBody(_Body):
    streaming: bool | None = Field(default=None, description="True starts the live video, false stops it.")
    bitrate_kbps: UInt32 | None = None
    fps: UInt32 | None = None
    request_idr: bool = Field(default=False, description="Ask for a whole picture now, as a viewer that has just come needs.")


class TrajectoryPlayBody(_Body):
    trajectory_id: str


class LockTargetBody(_Body):
    target_id: int = Field(
        description="The `target_id` of one of the `telemetry.targets` that the robot does not report as lost "
        "(`target_state` 2): a lost one is refused with `TARGET_NOT_IN_VIEW`."
    )
    # the point that was clicked: with two targets of the same id, the nearest one is taken
    x: float | None = None
    y: float | None = None

    @model_validator(mode="after")
    def _x_and_y_go_together(self) -> LockTargetBody:
        if (self.x is None) != (self.y is None):
            raise ValueError("give both x and y, or neither")
        return self


class LockPointBody(_Body):
    x: float = Field(description="From 0, the left edge of the picture, to 1.")
    y: float = Field(description="From 0, the top of the picture, to 1.")


class FollowModeBody(_Body):
    sub_mode: int = Field(default=1, description="1 is Spotlight, 0 Manual.")
    distance_m: float | None = Field(default=None, description="Ignored: it is for Follow.")
    orbit_speed: float | None = Field(default=None, description="Ignored: it is for Follow.")


class IntValueBody(_Body):
    value: int


class SoundEffectBody(_Body):
    value: UInt32 = Field(description="The `id` of one of the `sound_effects` in `/api/catalog`.")


class TargetTypeBody(_Body):
    value: UInt32 = Field(
        description="The type of target to look for. The command that takes it, `/cmd/tracking/model_switch_cmd`, is not in "
        "Mondo's reference, so what 0, 1 and 2 select was not checked."
    )


class GameStartBody(_Body):
    game_type: UInt32 = Field(description="The `id` of one of the `games` in `/api/catalog`.")


class GameActionBody(_Body):
    action: str = Field(description="`pause`, `resume`, `restart` or `stop`. Any other word stops the game too.")


class GameInputBody(_Body):
    pitch_deg: float = 0.0
    roll_deg: float = 0.0
    yaw_deg: float = 0.0
    jump: bool = False
    action_pressed: bool = False


class PlayFileBody(_Body):
    audio_path: str = Field(description="Where the file is on the robot.")
    play_action: UInt32 = Field(default=1, description="1 plays, 0 stops.")


class MicSelectBody(_Body):
    kind: int = Field(default=0, ge=0, le=2, description="0 is no microphone, 1 the robot's own, 2 a Bluetooth one.")
    mac: str = Field(default="", description="The address of the Bluetooth microphone. Only `kind` 2 reads it.")

    @field_validator("mac")
    @classmethod
    def _mac_is_an_address_where_it_is_read(cls, mac: str, info: ValidationInfo) -> str:
        """The library reads the address with `kind` 2 only, and sends zeros with the others: whatever is there then is not
        checked. With `kind` 2, an empty address is still sent as zeros."""
        if info.data.get("kind") == 2:
            AudioController.encode_mac6(mac)  # its ValueError becomes the 422
        return mac


class ParamsUpdateBody(_Body):
    values: dict[str, Any] = Field(description="The new value of each parameter, by its `key` in the `params` of `/api/catalog`.")


class LedExpressionBody(_Body):
    effect: str = Field(default="happy.csv", description="One of the `led_presets` in `/api/catalog`.")
    play_count: int = Field(default=1, description="How many times to play it.")


class LedRgbBody(_Body):
    r: int = 0
    g: int = 210
    b: int = 255


class UwbVibrateBody(_Body):
    slot: UInt32 = Field(default=0, description="Which remote control.")
    level: UInt32 = 2


class HmsCodeBody(_Body):
    code: str = Field(default="0x01010001", description="The code of the fault, in hexadecimal.")
    instance: int = 0

    @field_validator("code")
    @classmethod
    def _code_is_hexadecimal(cls, code: str) -> str:
        """`clear_hms_fault` and `inject_hms_fault` read it with `int(code, 16)`, and a fault code has 32 bits."""
        try:
            fits = 0 <= int(code, 16) <= UINT32_MAX
        except ValueError:
            fits = False
        if not fits:
            raise ValueError("not a hexadecimal number of 32 bits, such as 0xF0010012")
        return code


class HmsInjectBody(HmsCodeBody):
    # The simulator puts the instance in a message, where it is a number of 32 bits. `clear_hms_fault` only looks it up.
    instance: UInt32 = 0


class WifiConnectBody(_Body):
    ssid: str
    password: str = ""
    security: WifiSecurity = 2


class WifiProvisionBody(_Body):
    ssid: str
    password: str = ""
    security: WifiSecurity = 2
    switch_connection: bool = Field(default=True, description="Connect to the robot on your Wi-Fi once it is there.")
    timeout_sec: int = Field(default=25, description="How many seconds the robot may take to join.")
