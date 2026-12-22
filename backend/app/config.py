"""运行配置：全部来自环境变量，密钥只在服务端读取。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


@dataclass
class Settings:
    llm_provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "none"))
    deepseek_api_key: str = field(default_factory=lambda: os.getenv("DEEPSEEK_API_KEY", ""))
    deepseek_base_url: str = field(default_factory=lambda: os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"))
    deepseek_model: str = field(default_factory=lambda: os.getenv("DEEPSEEK_MODEL", "deepseek-chat"))
    model_config_id: str = field(default_factory=lambda: os.getenv("MODEL_CONFIG_ID", "offline-demo"))
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("DATA_DIR", str(PROJECT_ROOT / "data"))))
    fixtures_path: Path = field(default_factory=lambda: Path(os.getenv("FIXTURES_PATH", str(PROJECT_ROOT / "fixtures" / "demo_materials.json"))))
    budget_standard_model_calls: int = field(default_factory=lambda: _env_int("BUDGET_STANDARD_MODEL_CALLS", 12))
    budget_standard_retrieval_calls: int = field(default_factory=lambda: _env_int("BUDGET_STANDARD_RETRIEVAL_CALLS", 16))
    budget_deep_model_calls: int = field(default_factory=lambda: _env_int("BUDGET_DEEP_MODEL_CALLS", 24))
    budget_deep_retrieval_calls: int = field(default_factory=lambda: _env_int("BUDGET_DEEP_RETRIEVAL_CALLS", 32))
    max_concurrency: int = field(default_factory=lambda: _env_int("MAX_CONCURRENCY", 3))

    @property
    def database_path(self) -> Path:
        return Path(os.getenv("DATABASE_PATH", str(self.data_dir / "research.db")))

    @property
    def checkpoint_path(self) -> Path:
        return Path(os.getenv("CHECKPOINT_PATH", str(self.data_dir / "checkpoints.db")))

    @property
    def materials_dir(self) -> Path:
        return Path(os.getenv("MATERIALS_DIR", str(self.data_dir / "materials")))

    @property
    def llm_enabled(self) -> bool:
        return self.llm_provider == "deepseek" and bool(self.deepseek_api_key)

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.materials_dir.mkdir(parents=True, exist_ok=True)


def _load_dotenv() -> None:
    """读取项目根目录 .env（若存在）；已存在的进程环境变量优先。"""
    env_file = PROJECT_ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key and key not in os.environ:
            os.environ[key] = value.strip().strip('"').strip("'")


def load_settings() -> Settings:
    _load_dotenv()
    return Settings()
