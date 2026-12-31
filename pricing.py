from typing import Dict, Optional, Tuple
import httpx

LITELLM_PRICING_URL = (
    "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json"
)

# 네트워크 오류 시 사용할 기본 Fallback 단가 (USD per token)
FALLBACK_PRICES: Dict[str, Tuple[float, float]] = {
    "gpt-4o": (2.50 / 1_000_000, 10.00 / 1_000_000),
    "gpt-4o-mini": (0.15 / 1_000_000, 0.60 / 1_000_000),
    "claude-3-5-sonnet": (3.00 / 1_000_000, 15.00 / 1_000_000),
    "claude-3-5-haiku": (0.80 / 1_000_000, 4.00 / 1_000_000),
    "gemini-1.5-pro": (1.25 / 1_000_000, 5.00 / 1_000_000),
    "gemini-1.5-flash": (0.075 / 1_000_000, 0.30 / 1_000_000),
}


class PricingEngine:
    def __init__(self) -> None:
        self._prices: Dict[str, dict] = {}
        self._loaded = False

    async def load(self) -> None:
        if self._loaded:
            return
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(LITELLM_PRICING_URL)
                resp.raise_for_status()
                self._prices = resp.json()
        except Exception:
            self._prices = {}
        self._loaded = True

    def get_token_costs(self, model: Optional[str]) -> Optional[Tuple[float, float]]:
        if not model or model in {"unknown", "agent"}:
            return None

        if model in self._prices:
            info = self._prices[model]
            in_cost = info.get("input_cost_per_token")
            out_cost = info.get("output_cost_per_token")
            if in_cost is not None and out_cost is not None:
                return float(in_cost), float(out_cost)

        # 부분 일치 fallback
        model_lower = model.lower()
        for key, costs in FALLBACK_PRICES.items():
            if key in model_lower:
                return costs
        return None

    def estimate_scale_costs(
        self,
        model: Optional[str],
        rule: str,
        avg_in_tokens: int = 1000,
        avg_out_tokens: int = 500,
    ) -> str:
        """1k / 10k / 100k 호출 기준 예상 비용 문자열 반환"""
        costs = self.get_token_costs(model)
        if not costs:
            return "N/A"

        in_cost, out_cost = costs
        cost_per_call = (avg_in_tokens * in_cost) + (avg_out_tokens * out_cost)

        # 루프 내 호출은 보수적으로 10회 반복 가정
        multiplier = 10 if rule == "LLM_CALL_IN_LOOP" else 1
        c1k = cost_per_call * 1_000 * multiplier
        c10k = cost_per_call * 10_000 * multiplier
        c100k = cost_per_call * 100_000 * multiplier

        return f"`${c1k:,.1f}` / `${c10k:,.0f}` / `${c100k:,.0f}`"