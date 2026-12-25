"""Synthetic protocol fixture. Understands only the generated tones and sample text."""

import json
import struct
import sys
import wave


PHRASES = {
    "La lluvia terminó.": "The rain stopped.",
    "Abre la ventana.": "Open the window.",
    "Hoy hablamos de las nubes.": "Today we talk about clouds.",
    "Las gotas reflejan la luz.": "The droplets reflect light.",
    "Un arcoíris aparece.": "A rainbow appears.",
    "El cielo está despejado.": "The sky is clear.",
}


def run(request):
    if request["task"] == "asr":
        with wave.open(request["wav"], "rb") as source:
            samples = [x[0] for x in struct.iter_unpack("<h", source.readframes(16000))]
        crossings = sum(a <= 0 < b for a, b in zip(samples, samples[1:]))
        return {440: "La lluvia terminó.", 660: "Abre la ventana."}[crossings]
    if request["target"] != "en":
        raise ValueError
    return "\n".join(PHRASES[line] for line in request["text"].splitlines() if line)


if __name__ == "__main__":
    result = run(json.loads(sys.stdin.buffer.read()))
    print(json.dumps({"text": result}))
