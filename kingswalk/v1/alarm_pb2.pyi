from google.protobuf.internal import containers as _containers
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class Alarm(_message.Message):
    __slots__ = ("alarm_id", "plant_id", "run_id", "onset_sample", "raised_sample", "priority", "signals", "statistic", "threshold", "shelved", "source", "detector_onset_sample")
    class Priority(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
        __slots__ = ()
        PRIORITY_UNSPECIFIED: _ClassVar[Alarm.Priority]
        PRIORITY_LOW: _ClassVar[Alarm.Priority]
        PRIORITY_MEDIUM: _ClassVar[Alarm.Priority]
        PRIORITY_HIGH: _ClassVar[Alarm.Priority]
    PRIORITY_UNSPECIFIED: Alarm.Priority
    PRIORITY_LOW: Alarm.Priority
    PRIORITY_MEDIUM: Alarm.Priority
    PRIORITY_HIGH: Alarm.Priority
    ALARM_ID_FIELD_NUMBER: _ClassVar[int]
    PLANT_ID_FIELD_NUMBER: _ClassVar[int]
    RUN_ID_FIELD_NUMBER: _ClassVar[int]
    ONSET_SAMPLE_FIELD_NUMBER: _ClassVar[int]
    RAISED_SAMPLE_FIELD_NUMBER: _ClassVar[int]
    PRIORITY_FIELD_NUMBER: _ClassVar[int]
    SIGNALS_FIELD_NUMBER: _ClassVar[int]
    STATISTIC_FIELD_NUMBER: _ClassVar[int]
    THRESHOLD_FIELD_NUMBER: _ClassVar[int]
    SHELVED_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    DETECTOR_ONSET_SAMPLE_FIELD_NUMBER: _ClassVar[int]
    alarm_id: str
    plant_id: str
    run_id: str
    onset_sample: int
    raised_sample: int
    priority: Alarm.Priority
    signals: _containers.RepeatedScalarFieldContainer[str]
    statistic: float
    threshold: float
    shelved: bool
    source: str
    detector_onset_sample: int
    def __init__(self, alarm_id: _Optional[str] = ..., plant_id: _Optional[str] = ..., run_id: _Optional[str] = ..., onset_sample: _Optional[int] = ..., raised_sample: _Optional[int] = ..., priority: _Optional[_Union[Alarm.Priority, str]] = ..., signals: _Optional[_Iterable[str]] = ..., statistic: _Optional[float] = ..., threshold: _Optional[float] = ..., shelved: _Optional[bool] = ..., source: _Optional[str] = ..., detector_onset_sample: _Optional[int] = ...) -> None: ...
