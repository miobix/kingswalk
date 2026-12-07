from kingswalk.v1 import alarm_pb2 as _alarm_pb2
from kingswalk.v1 import sensor_pb2 as _sensor_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class AssessRequest(_message.Message):
    __slots__ = ("alarm", "window")
    ALARM_FIELD_NUMBER: _ClassVar[int]
    WINDOW_FIELD_NUMBER: _ClassVar[int]
    alarm: _alarm_pb2.Alarm
    window: _containers.RepeatedCompositeFieldContainer[_sensor_pb2.SensorSample]
    def __init__(self, alarm: _Optional[_Union[_alarm_pb2.Alarm, _Mapping]] = ..., window: _Optional[_Iterable[_Union[_sensor_pb2.SensorSample, _Mapping]]] = ...) -> None: ...

class AssessResponse(_message.Message):
    __slots__ = ("result",)
    RESULT_FIELD_NUMBER: _ClassVar[int]
    result: TriageResult
    def __init__(self, result: _Optional[_Union[TriageResult, _Mapping]] = ...) -> None: ...

class FollowRequest(_message.Message):
    __slots__ = ("alarm", "idle_s")
    ALARM_FIELD_NUMBER: _ClassVar[int]
    IDLE_S_FIELD_NUMBER: _ClassVar[int]
    alarm: _alarm_pb2.Alarm
    idle_s: float
    def __init__(self, alarm: _Optional[_Union[_alarm_pb2.Alarm, _Mapping]] = ..., idle_s: _Optional[float] = ...) -> None: ...

class FollowResponse(_message.Message):
    __slots__ = ("result",)
    RESULT_FIELD_NUMBER: _ClassVar[int]
    result: TriageResult
    def __init__(self, result: _Optional[_Union[TriageResult, _Mapping]] = ...) -> None: ...

class TriageResult(_message.Message):
    __slots__ = ("alarm_id", "fault_class", "confidence", "explanation", "citations", "path", "window_samples", "window_end_sample", "anchor_sample", "config")
    ALARM_ID_FIELD_NUMBER: _ClassVar[int]
    FAULT_CLASS_FIELD_NUMBER: _ClassVar[int]
    CONFIDENCE_FIELD_NUMBER: _ClassVar[int]
    EXPLANATION_FIELD_NUMBER: _ClassVar[int]
    CITATIONS_FIELD_NUMBER: _ClassVar[int]
    PATH_FIELD_NUMBER: _ClassVar[int]
    WINDOW_SAMPLES_FIELD_NUMBER: _ClassVar[int]
    WINDOW_END_SAMPLE_FIELD_NUMBER: _ClassVar[int]
    ANCHOR_SAMPLE_FIELD_NUMBER: _ClassVar[int]
    CONFIG_FIELD_NUMBER: _ClassVar[int]
    alarm_id: str
    fault_class: int
    confidence: float
    explanation: str
    citations: _containers.RepeatedCompositeFieldContainer[Citation]
    path: str
    window_samples: int
    window_end_sample: int
    anchor_sample: int
    config: str
    def __init__(self, alarm_id: _Optional[str] = ..., fault_class: _Optional[int] = ..., confidence: _Optional[float] = ..., explanation: _Optional[str] = ..., citations: _Optional[_Iterable[_Union[Citation, _Mapping]]] = ..., path: _Optional[str] = ..., window_samples: _Optional[int] = ..., window_end_sample: _Optional[int] = ..., anchor_sample: _Optional[int] = ..., config: _Optional[str] = ...) -> None: ...

class Citation(_message.Message):
    __slots__ = ("kind", "ref")
    KIND_FIELD_NUMBER: _ClassVar[int]
    REF_FIELD_NUMBER: _ClassVar[int]
    kind: str
    ref: str
    def __init__(self, kind: _Optional[str] = ..., ref: _Optional[str] = ...) -> None: ...
