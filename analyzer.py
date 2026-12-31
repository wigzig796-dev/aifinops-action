import ast
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set

try:
    import yaml
except ImportError:
    yaml = None

# 1. 주요 LLM SDK 메서드명 및 인자 힌트
LLM_METHOD_NAMES = {"create", "generate_content", "invoke", "ainvoke", "completion"}
LLM_KWARG_HINTS = {"model", "messages", "prompt", "contents"}

# 2. Retry 데코레이터 라이브러리별 함수명 및 상한선 인자
RETRY_DECORATOR_NAMES = {"retry", "on_exception", "on_predicate"}
RETRY_LIMIT_KWARGS = {
    "stop",
    "max_tries",
    "max_time",
    "stop_max_attempt_number",
    "stop_max_delay",
}

# 3. 주요 AI 에이전트 프레임워크별 생성자/실행 메서드 및 반복 상한 인자
AGENT_CALL_TARGETS = {
    "AgentExecutor": {"max_iterations", "max_execution_time"},
    "Agent": {"max_iter", "max_execution_time"},
    "ConversableAgent": {"max_consecutive_auto_reply"},
    "AssistantAgent": {"max_consecutive_auto_reply"},
    "Runner": {"max_turns"},
}

# 인라인 무시 주석 패턴:
#   # aifinops: ignore
#   # aifinops: ignore[LLM_CALL_IN_LOOP, MISSING_MAX_TOKENS]
IGNORE_PATTERN = re.compile(
    r"#\s*aifinops\s*:\s*ignore(?:\s*\[\s*([A-Z0-9_,\s]+)\s*\])?",
    re.IGNORECASE,
)


@dataclass
class FinOpsConfig:
    custom_llm_functions: Set[str] = field(default_factory=set)
    ignore_rules: Set[str] = field(default_factory=set)


@dataclass
class Finding:
    file_path: str
    line: int
    severity: str       # "CRITICAL" | "WARNING"
    rule: str
    model: Optional[str]
    message: str


def load_config(config_path: str = ".aifinops.yml") -> FinOpsConfig:
    """레포지토리 루트의 .aifinops.yml을 읽어 설정을 반환합니다."""
    path = Path(config_path)
    if not path.exists() or yaml is None:
        return FinOpsConfig()

    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return FinOpsConfig()

    return FinOpsConfig(
        custom_llm_functions=set(data.get("custom_llm_functions", []) or []),
        ignore_rules={r.upper() for r in (data.get("ignore_rules", []) or [])},
    )


def parse_ignore_comments(source_code: str) -> Dict[int, Optional[Set[str]]]:
    """
    각 라인의 '# aifinops: ignore' 주석을 파싱합니다.
    - 값이 None이면 해당 라인의 모든 규칙 무시
    - 값이 Set[str]이면 지정된 규칙만 무시
    """
    ignored_lines: Dict[int, Optional[Set[str]]] = {}
    for lineno, line in enumerate(source_code.splitlines(), start=1):
        match = IGNORE_PATTERN.search(line)
        if not match:
            continue
        rules_str = match.group(1)
        if rules_str:
            rules = {r.strip().upper() for r in rules_str.split(",") if r.strip()}
            ignored_lines[lineno] = rules
        else:
            ignored_lines[lineno] = None
    return ignored_lines


class LLMFinOpsVisitor(ast.NodeVisitor):
    def __init__(
        self,
        file_path: str,
        config: FinOpsConfig,
        ignored_lines: Dict[int, Optional[Set[str]]],
    ):
        self.file_path = file_path
        self.config = config
        self.ignored_lines = ignored_lines
        self.loop_depth = 0
        self.findings: List[Finding] = []

    def _add_finding(self, finding: Finding) -> None:
        """전역 ignore_rules 및 인라인 '# aifinops: ignore' 주석을 체크한 뒤 추가합니다."""
        rule_upper = finding.rule.upper()

        if rule_upper in self.config.ignore_rules:
            return

        for check_line in (finding.line, finding.line - 1):
            if check_line in self.ignored_lines:
                rules = self.ignored_lines[check_line]
                if rules is None or rule_upper in rules:
                    return

        self.findings.append(finding)

    # --- Loop 추적 ---
    def _visit_loop(self, node: ast.AST):
        self.loop_depth += 1
        self.generic_visit(node)
        self.loop_depth -= 1

    def visit_For(self, node: ast.For):
        self._visit_loop(node)

    def visit_AsyncFor(self, node: ast.AsyncFor):
        self._visit_loop(node)

    def visit_While(self, node: ast.While):
        self._visit_loop(node)

    # --- 함수 데코레이터 검사 (상한선 없는 Retry 탐지) ---
    def _visit_function(self, node: ast.AST):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            unbounded_decorators = self._find_unbounded_retry_decorators(node.decorator_list)
            if unbounded_decorators and self._contains_llm_call(node):
                for dec_line, dec_name in unbounded_decorators:
                    self._add_finding(
                        Finding(
                            file_path=self.file_path,
                            line=dec_line,
                            severity="CRITICAL",
                            rule="UNBOUNDED_RETRY",
                            model="unknown",
                            message=(
                                f"LLM 호출 함수 `{node.name}`에 상한선 없는 `@{dec_name}` 데코레이터가 적용되었습니다. "
                                "(`stop=stop_after_attempt(3)` 또는 `max_tries` 설정 필수)"
                            ),
                        )
                    )
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef):
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef):
        self._visit_function(node)

    # --- 함수/메서드 호출 검사 ---
    def visit_Call(self, node: ast.Call):
        func_name = self._get_func_name(node.func)
        kwarg_names = {kw.arg for kw in node.keywords if kw.arg}

        is_custom = func_name in self.config.custom_llm_functions
        is_sdk = self._is_sdk_llm_call(func_name, kwarg_names)

        if is_sdk or is_custom:
            model_name = self._extract_model_name(node)

            if self.loop_depth > 0:
                self._add_finding(
                    Finding(
                        file_path=self.file_path,
                        line=node.lineno,
                        severity="CRITICAL",
                        rule="LLM_CALL_IN_LOOP",
                        model=model_name,
                        message=(
                            f"Loop(depth={self.loop_depth}) 내부에서 LLM 호출(`{func_name}`)이 감지되었습니다. "
                            "배치 처리(Batch API) 또는 캐싱 적용을 권장합니다."
                        ),
                    )
                )

            if is_sdk and not ({"max_tokens", "max_completion_tokens", "max_output_tokens"} & kwarg_names):
                self._add_finding(
                    Finding(
                        file_path=self.file_path,
                        line=node.lineno,
                        severity="WARNING",
                        rule="MISSING_MAX_TOKENS",
                        model=model_name,
                        message="출력 토큰 상한(`max_tokens`)이 설정되지 않아 예상치 못한 비용이 발생할 수 있습니다.",
                    )
                )

        self._check_agent_max_iterations(node, func_name, kwarg_names)
        self.generic_visit(node)

    # --- 헬퍼 메서드 ---
    def _find_unbounded_retry_decorators(self, decorators: List[ast.expr]) -> List[tuple]:
        results = []
        for dec in decorators:
            if isinstance(dec, (ast.Name, ast.Attribute)):
                name = self._get_func_name(dec)
                if name in RETRY_DECORATOR_NAMES:
                    results.append((dec.lineno, name))
            elif isinstance(dec, ast.Call):
                name = self._get_func_name(dec.func)
                if name in RETRY_DECORATOR_NAMES:
                    kwarg_names = {kw.arg for kw in dec.keywords if kw.arg}
                    if not (kwarg_names & RETRY_LIMIT_KWARGS):
                        results.append((dec.lineno, name))
        return results

    def _contains_llm_call(self, func_node: ast.AST) -> bool:
        for child in ast.walk(func_node):
            if isinstance(child, ast.Call):
                fname = self._get_func_name(child.func)
                kwargs = {kw.arg for kw in child.keywords if kw.arg}
                if fname in self.config.custom_llm_functions or self._is_sdk_llm_call(fname, kwargs):
                    return True
        return False

    def _check_agent_max_iterations(
        self, node: ast.Call, func_name: str, kwarg_names: Set[str]
    ) -> None:
        if func_name in AGENT_CALL_TARGETS:
            required_keys = AGENT_CALL_TARGETS[func_name]
            if not (kwarg_names & required_keys):
                expected = " 또는 ".join(sorted(required_keys))
                self._add_finding(
                    Finding(
                        file_path=self.file_path,
                        line=node.lineno,
                        severity="CRITICAL",
                        rule="MISSING_AGENT_MAX_ITERATIONS",
                        model="agent",
                        message=(
                            f"`{func_name}`에 반복 횟수 상한({expected})이 누락되었습니다. "
                            "에이전트가 툴 호출 루프에 빠질 경우 API 비용이 무제한 발생할 수 있습니다."
                        ),
                    )
                )

        if isinstance(node.func, ast.Attribute) and func_name in {"run", "run_sync"}:
            owner = self._get_func_name(node.func.value)
            if owner == "Runner" and "max_turns" not in kwarg_names:
                self._add_finding(
                    Finding(
                        file_path=self.file_path,
                        line=node.lineno,
                        severity="CRITICAL",
                        rule="MISSING_AGENT_MAX_ITERATIONS",
                        model="agent",
                        message="`Runner.run` 호출에 `max_turns` 상한이 지정되지 않았습니다.",
                    )
                )

    def _is_sdk_llm_call(self, func_name: str, kwarg_names: Set[str]) -> bool:
        return func_name in LLM_METHOD_NAMES and bool(kwarg_names & LLM_KWARG_HINTS)

    def _get_func_name(self, func: ast.AST) -> str:
        if isinstance(func, ast.Attribute):
            return func.attr
        if isinstance(func, ast.Name):
            return func.id
        return ""

    def _extract_model_name(self, node: ast.Call) -> Optional[str]:
        for kw in node.keywords:
            if kw.arg == "model" and isinstance(kw.value, ast.Constant):
                return str(kw.value.value)
        return "unknown"


def analyze_python_code(
    file_path: str,
    source_code: str,
    config: Optional[FinOpsConfig] = None,
) -> List[Finding]:
    try:
        tree = ast.parse(source_code)
    except SyntaxError:
        return []

    cfg = config or load_config()
    ignored_lines = parse_ignore_comments(source_code)
    visitor = LLMFinOpsVisitor(file_path, cfg, ignored_lines)
    visitor.visit(tree)
    return visitor.findings