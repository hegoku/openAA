from dataclasses import dataclass

@dataclass
class CompressionConfig:
    global_threshold_tokens: int = 128000
    event_threshold_tokens: int = 300
    prompt_template_path: str = './prompt/file_compression.md'
    storage_path: str = '.agent/session'
