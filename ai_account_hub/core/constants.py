"""Provider and UI constant tables: provider colors/initials, project dot
colors, provider/sort/card-template choices, and the per-provider Online links.

Pure data (no imports); hub_core pulls these in via ``from .constants import *``."""

from __future__ import annotations

PROVIDER_COLORS = {
    "codex": "#4d92d6",
    "claude": "#c17c4e",
    "cursor": "#8f86d9",
    "antigravity": "#a86bd6",
    "api": "#19706b",
}

PROVIDER_INITIALS = {
    "codex": "CX",
    "claude": "CC",
    "cursor": "GB",
    "antigravity": "AG",
    "api": "ALL",
}

PROJECT_DOT_COLORS = ["#e8698f", "#4fb37a", "#9d5fd6", "#4a9fd6", "#dcb04a", "#d6614a"]

PROVIDER_CHOICES = [
    ("Codex", "codex"),
    ("Claude Code", "claude"),
    ("Grok Build", "cursor"),
    ("Antigravity", "antigravity"),
]

SORT_CHOICES = ["Manual", "Name", "Provider", "State", "Session left", "Weekly left", "Last refresh"]
CARD_TEMPLATE_CHOICES = ["Balanced", "Compact", "Plan Chips", "Usage First", "Identity"]

ONLINE_LINKS = {
    "codex": [
        {"key": "chat", "label": "ChatGPT", "url": "https://chatgpt.com/"},
        {"key": "billing", "label": "ChatGPT Billing", "url": "https://chatgpt.com/"},
        {"key": "workspace-billing", "label": "Workspace Billing", "url": "https://chatgpt.com/admin/billing"},
        {"key": "api-billing", "label": "API Billing", "url": "https://platform.openai.com/account/billing/overview"},
        {"key": "api-usage", "label": "API Usage", "url": "https://platform.openai.com/usage"},
        {"key": "api-keys", "label": "API Keys", "url": "https://platform.openai.com/api-keys"},
        {"key": "support", "label": "OpenAI Help", "url": "https://help.openai.com/"},
    ],
    "claude": [
        {"key": "chat", "label": "Claude Chat", "url": "https://claude.ai/"},
        {"key": "billing", "label": "Billing", "url": "https://claude.ai/settings/billing"},
        {"key": "usage", "label": "Usage", "url": "https://claude.ai/settings/usage"},
        {"key": "console-billing", "label": "Console Billing", "url": "https://platform.claude.com/settings/billing"},
        {"key": "console-usage", "label": "Console Usage", "url": "https://platform.claude.com/usage"},
        {"key": "console-limits", "label": "Console Limits", "url": "https://platform.claude.com/settings/limits"},
        {"key": "support", "label": "Claude Support", "url": "https://support.claude.com/"},
        {"key": "code-docs", "label": "Code Costs", "url": "https://code.claude.com/docs/en/costs"},
    ],
    "cursor": [
        # Grok Build profiles keep the historical "cursor" key.
        {"key": "dashboard", "label": "Grok Build dashboard", "url": "https://grok.com/dashboard"},
        {"key": "usage", "label": "Grok Build usage", "url": "https://grok.com/dashboard/usage"},
        {"key": "billing", "label": "Grok Billing", "url": "https://grok.com/dashboard/billing"},
        {"key": "bot", "label": "Grok Bot usage and resets", "url": "https://docs.grok.com/grok-bot/settings-and-notifications#use-a-usage-limit-reset"},
        {"key": "docs", "label": "Grok Build docs", "url": "https://docs.grok.com/build/overview"},
    ],
    "antigravity": [
        {"key": "home", "label": "Antigravity", "url": "https://antigravity.google/"},
        {"key": "pricing", "label": "Pricing", "url": "https://antigravity.google/pricing"},
        {"key": "plans", "label": "Plans", "url": "https://antigravity.google/docs/plans"},
        {"key": "credits", "label": "AI Credits", "url": "https://antigravity.google/docs/cli/credits"},
        {"key": "cli", "label": "CLI Docs", "url": "https://antigravity.google/docs/cli-overview"},
    ],
}
