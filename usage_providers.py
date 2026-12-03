from dataclasses import dataclass


@dataclass(frozen=True)
class UsageProvider:
    key: str
    label: str
    bar_label: str
    accent: str
    process_names: tuple[str, ...] = ()
    requires_running: bool = False
    keep_seconds: int = 900
    reader: str = ""


PROVIDERS = (
    UsageProvider("codex", "Codex", "Codex", "#45a79a",
                  ("codex.exe",), requires_running=True),
    UsageProvider("claude", "Claude", "Claude", "#d97757", ("claude.exe",)),
    UsageProvider("opencode", "OpenCode", "OC", "#cf6a8b",
                  ("opencode.exe", "opencode-cli.exe"), requires_running=True,
                  reader="opencode_usage_api"),
    UsageProvider("kimi", "Kimi Code", "Kimi", "#1877f2",
                  ("kimi code.exe", "kimi.exe"), requires_running=True,
                  reader="kimi_usage_api"),
    UsageProvider("antigravity", "Antigravity", "AG", "#34a853",
                  ("antigravity.exe", "antigravity ide.exe"),
                  requires_running=True, reader="antigravity_usage_api"),
    UsageProvider("copilot", "GitHub Copilot", "Copilot", "#6f42c1",
                  reader="copilot_usage_api"),
)

PROVIDER_BY_KEY = {provider.key: provider for provider in PROVIDERS}
RUNNING_CLIENT_ORDER = ("claude", "codex", "opencode", "kimi", "antigravity")
