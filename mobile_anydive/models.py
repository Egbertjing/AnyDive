from dataclasses import asdict, dataclass
import os
import re


@dataclass(frozen=True)
class Models:
    vision: str = "gpt-6.1-terra"
    realtime: str = "gpt-realtime-2.1"
    transcription: str = "gpt-4o-mini-transcribe"

    @classmethod
    def options(cls):
        options = {}
        defaults = asdict(cls())
        defaults["vision"] += ",gpt-4o"
        defaults["transcription"] += ",gpt-4o-transcribe"
        for name, default in defaults.items():
            env = f"ANYDIVE_{name.upper()}_MODELS"
            ids = [s.strip() for s in os.getenv(env, default).split(",")]
            if not all(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}", s) for s in ids):
                raise ValueError(f"Invalid model ID in {env}")
            options[name] = list(dict.fromkeys(ids))
        return options

    @classmethod
    def select(cls, options, selection):
        if not isinstance(selection, dict) or selection.keys() - options.keys():
            raise ValueError("Invalid model selection")
        values = {}
        for name, ids in options.items():
            value = selection.get(name, ids[0])
            if value not in ids:
                raise ValueError("Model is unavailable")
            values[name] = value
        return cls(**values)
