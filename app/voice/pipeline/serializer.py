"""Browser test call wire format: binary messages are PCM16 mono audio, text is JSON."""

from __future__ import annotations

import json

from pipecat.frames.frames import (
    Frame,
    InputAudioRawFrame,
    InterruptionFrame,
    OutputAudioRawFrame,
    OutputTransportMessageUrgentFrame,
)
from pipecat.serializers.base_serializer import FrameSerializer

BROWSER_IN_RATE = 16_000


class BrowserSerializer(FrameSerializer):
    async def serialize(self, frame: Frame) -> list[str | bytes]:
        if isinstance(frame, OutputAudioRawFrame):
            return [frame.audio]
        if isinstance(frame, InterruptionFrame):
            return [json.dumps({"type": "clear"})]  # drop audio the page has not played yet
        if isinstance(frame, OutputTransportMessageUrgentFrame):
            return [json.dumps(frame.message, ensure_ascii=False)]
        return []

    async def deserialize(self, data: str | bytes) -> list[Frame]:
        if isinstance(data, bytes) and data and len(data) % 2 == 0:
            return [InputAudioRawFrame(audio=data, sample_rate=BROWSER_IN_RATE, num_channels=1)]
        return []
