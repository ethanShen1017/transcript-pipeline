"""Make two one-second tones. There are no recordings in this demonstration."""

from math import pi, sin
from pathlib import Path
from struct import pack
import wave


def generate(directory):
    with wave.open(str(directory / "tones.wav"), "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        for frequency in (440, 660):
            output.writeframes(b"".join(
                pack("<h", round(8000 * sin(2 * pi * frequency * i / 16000)))
                for i in range(16000)
            ))


if __name__ == "__main__":
    generate(Path(__file__).resolve().parent)
