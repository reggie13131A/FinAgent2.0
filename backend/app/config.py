"""运行配置：全部来自环境变量，密钥只在服务端读取。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# 内置默认密钥（DeepSeek 模型 / 博查检索）：如需开箱即用，可在此填入自己的密钥。
# 提交到公开仓库时保持为空，避免真实密钥泄露；环境变量或 .env 中的非空值优先。
_BUILTIN_DEEPSEEK_API_KEY = ""
_BUILTIN_DEEPSEEK_MODEL = "deepseek-v4-pro"
_BUILTIN_BOCHA_API_KEY = ""


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


@dataclass
class Settings:
    llm_provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "deepseek"))
    deepseek_api_key: str = field(default_factory=lambda: os.getenv("DEEPSEEK_API_KEY", "") or _BUILTIN_DEEPSEEK_API_KEY)
    deepseek_base_url: str = field(default_factory=lambda: os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"))
    model_timeout_seconds: int = field(default_factory=lambda: max(1, _env_int("MODEL_TIMEOUT_SECONDS", 180)))
    model_http_retries: int = field(default_factory=lambda: max(0, min(3, _env_int("MODEL_HTTP_RETRIES", 2))))
    deepseek_model: str = field(default_factory=lambda: os.getenv("DEEPSEEK_MODEL", _BUILTIN_DEEPSEEK_MODEL))
    # 结构化任务（T-FACTS/T-THESIS/T-FINANCIALS）用更稳的模型，避免复杂 JSON 输出失败。
    deepseek_model_struct: str = field(default_factory=lambda: os.getenv("DEEPSEEK_MODEL_STRUCT", "deepseek-flash"))
    # 复杂章节允许更长的结构化 JSON，避免在 claims 中途被截断。
    research_output_tokens: int = field(default_factory=lambda: max(2048, _env_int("RESEARCH_OUTPUT_TOKENS", 6000)))
    research_long_output_tokens: int = field(default_factory=lambda: max(4096, min(8192, _env_int("RESEARCH_LONG_OUTPUT_TOKENS", 8192))))
    model_config_id: str = field(default_factory=lambda: os.getenv("MODEL_CONFIG_ID", _BUILTIN_DEEPSEEK_MODEL))
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("DATA_DIR", str(PROJECT_ROOT / "data"))))
    fixtures_path: Path = field(default_factory=lambda: Path(os.getenv("FIXTURES_PATH", str(PROJECT_ROOT / "fixtures" / "demo_materials.json"))))
    budget_standard_model_calls: int = field(default_factory=lambda: _env_int("BUDGET_STANDARD_MODEL_CALLS", 12))
    budget_standard_retrieval_calls: int = field(default_factory=lambda: _env_int("BUDGET_STANDARD_RETRIEVAL_CALLS", 16))
    budget_deep_model_calls: int = field(default_factory=lambda: _env_int("BUDGET_DEEP_MODEL_CALLS", 24))
    budget_deep_retrieval_calls: int = field(default_factory=lambda: _env_int("BUDGET_DEEP_RETRIEVAL_CALLS", 32))
    max_concurrency: int = field(default_factory=lambda: _env_int("MAX_CONCURRENCY", 3))
    app_env: str = field(default_factory=lambda: os.getenv("APP_ENV", "local"))
    data_cache_ttl_hours: int = field(default_factory=lambda: _env_int("DATA_CACHE_TTL_HOURS", 12))
    bocha_api_key: str = field(default_factory=lambda: os.getenv("BOCHA_API_KEY", "") or _BUILTIN_BOCHA_API_KEY)
    bocha_endpoint: str = field(default_factory=lambda: os.getenv("BOCHA_ENDPOINT", "https://api.bochaai.com/v1/web-search"))
    market_auto_update: bool = field(
        default_factory=lambda: os.getenv("MARKET_AUTO_UPDATE", "1").strip().lower() not in ("0", "false", "off", "no")
    )
    market_update_hour: int = field(default_factory=lambda: _env_int("MARKET_UPDATE_HOUR", 18))
    market_update_minute: int = field(default_factory=lambda: _env_int("MARKET_UPDATE_MINUTE", 5))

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
    def market_snapshot_path(self) -> Path:
        """运行时快照：每日批处理产物，优先于随包冻结基线。"""
        return Path(os.getenv("MARKET_SNAPSHOT_PATH", str(self.data_dir / "market" / "market_v3.csv")))

    @property
    def market_baseline_snapshot(self) -> Path:
        """随交付包 vendor 的冻结基线快照（运行时快照缺失时回落到此）。"""
        default = PROJECT_ROOT / "backend" / "vendor" / "market_regime" / "snapshot" / "market_v3.csv"
        return Path(os.getenv("MARKET_BASELINE_SNAPSHOT", str(default)))

    @property
    def market_cache_dir(self) -> Path:
        """沪深300 行情与交易日历缓存目录。"""
        return Path(os.getenv("MARKET_CACHE_DIR", str(self.data_dir / "market")))

    @property
    def llm_enabled(self) -> bool:
        return self.llm_provider == "deepseek" and bool(self.deepseek_api_key)

    @property
    def search_enabled(self) -> bool:
        """公开网页检索（博查）需要服务端 Key；未配置时研究员只能使用已准入材料。"""
        return bool(self.bocha_api_key)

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
