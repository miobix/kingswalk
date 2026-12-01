from google.protobuf.internal import containers as _containers
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable
from typing import ClassVar as _ClassVar, Optional as _Optional

DESCRIPTOR: _descriptor.FileDescriptor

class SensorSample(_message.Message):
    __slots__ = ("plant_id", "run_id", "sample", "time_ms", "xmeas", "xmv", "active_faults")
    PLANT_ID_FIELD_NUMBER: _ClassVar[int]
    RUN_ID_FIELD_NUMBER: _ClassVar[int]
    SAMPLE_FIELD_NUMBER: _ClassVar[int]
    TIME_MS_FIELD_NUMBER: _ClassVar[int]
    XMEAS_FIELD_NUMBER: _ClassVar[int]
    XMV_FIELD_NUMBER: _ClassVar[int]
    ACTIVE_FAULTS_FIELD_NUMBER: _ClassVar[int]
    plant_id: str
    run_id: str
    sample: int
    time_ms: int
    xmeas: _containers.RepeatedScalarFieldContainer[float]
    xmv: _containers.RepeatedScalarFieldContainer[float]
    active_faults: _containers.RepeatedScalarFieldContainer[int]
    def __init__(self, plant_id: _Optional[str] = ..., run_id: _Optional[str] = ..., sample: _Optional[int] = ..., time_ms: _Optional[int] = ..., xmeas: _Optional[_Iterable[float]] = ..., xmv: _Optional[_Iterable[float]] = ..., active_faults: _Optional[_Iterable[int]] = ...) -> None: ...
