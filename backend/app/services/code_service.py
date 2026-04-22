import httpx
from typing import List, Dict, Any, Optional
from app.core.config import settings


async def execute_code(
    language: str,
    source_code: str,
    stdin: str = "",
    version: str = "*",
) -> Dict[str, Any]:
    """Execute code via Piston API — sandboxed, no local execution."""
    payload = {
        "language": language,
        "version": version,
        "files": [{"name": "main", "content": source_code}],
        "stdin": stdin,
        "args": [],
        "compile_timeout": 10000,
        "run_timeout": 5000,
        "compile_memory_limit": -1,
        "run_memory_limit": -1,
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{settings.PISTON_API_URL}/execute", json=payload
        )
        resp.raise_for_status()
        return resp.json()


async def run_test_cases(
    language: str,
    source_code: str,
    test_cases: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Run code against all test cases and return results."""
    results = []
    for i, tc in enumerate(test_cases):
        try:
            result = await execute_code(language, source_code, stdin=tc.get("input", ""))
            run_output = result.get("run", {})
            actual_output = run_output.get("stdout", "").strip()
            expected = tc.get("expected_output", "").strip()
            passed = actual_output == expected
            results.append(
                {
                    "test_case_index": i,
                    "passed": passed,
                    "actual_output": actual_output,
                    "expected_output": expected if not tc.get("is_hidden") else "***",
                    "stderr": run_output.get("stderr", ""),
                    "is_hidden": tc.get("is_hidden", False),
                    "execution_time_ms": run_output.get("time", 0),
                }
            )
        except Exception as e:
            results.append(
                {
                    "test_case_index": i,
                    "passed": False,
                    "error": str(e),
                    "is_hidden": tc.get("is_hidden", False),
                }
            )
    return results


async def get_available_runtimes() -> List[Dict[str, Any]]:
    """Fetch available language runtimes from Piston API."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(f"{settings.PISTON_API_URL}/runtimes")
        resp.raise_for_status()
        return resp.json()
