import json
import re

from typing import Callable

import pytest
from playwright.sync_api import Page, expect

BASE_URL = "http://localhost:3000"

OPERATORS = {
    "+": "key-add",
    "-": "key-subtract",
    "*": "key-multiply",
    "/": "key-divide",
}


class CalculatorPage:
    def __init__(self, page: Page) -> None:
        self.page = page
        self.clear_button = page.get_by_test_id("key-clear")
        self.equals_button = page.get_by_test_id("key-equals")
        self.result_display = page.get_by_test_id("calc-result")
        self.error_display = page.get_by_test_id("calc-error")

    def goto(self) -> None:
        self.page.goto(f"{BASE_URL}/app")
        expect(self.clear_button).to_be_visible()

    def press_number(self, num: int) -> None:
        if not isinstance(num, int) or isinstance(num, bool) or num < 0:
            raise ValueError(f"Invalid non-negative integer: {num}")
        for digit in str(num):
            self.page.get_by_test_id(f"key-{digit}").click()

    def press_operator(self, op: str) -> None:
        test_id = OPERATORS.get(op)
        if not test_id:
            raise ValueError(f"Unsupported operator: {op}")
        self.page.get_by_test_id(test_id).click()

    def clear(self) -> None:
        self.clear_button.click()
        expect(self.result_display).to_have_text(re.compile(r"^(0|)$"))

    def calculate(self, a: int, op: str, b: int) -> None:
        self.clear()
        self.press_number(a)
        self.press_operator(op)
        self.press_number(b)
        self.equals_button.click()

    def expect_result(self, expected_text: str) -> None:
        expect(self.error_display).to_be_empty()
        expect(self.result_display).to_have_text(expected_text)

    def expect_error(self) -> None:
        expect(self.error_display).not_to_be_empty()

    def get_snapshot(self) -> dict[str, str]:
        result_text = self.result_display.text_content() or ""
        error_text = self.error_display.text_content() or ""
        return {
            "result": result_text.strip(),
            "error": error_text.strip(),
        }


def login_as_alice(page: Page) -> None:
    page.goto(f"{BASE_URL}/login")
    page.get_by_test_id("oauth-google").click()
    page.get_by_test_id("mock-account-alice@gmail.com").click()
    expect(page).to_have_url(re.compile(r"/app"))


def imul32(a: int, b: int) -> int:
    a &= 0xFFFFFFFF
    b &= 0xFFFFFFFF
    prod = (a * b) & 0xFFFFFFFF
    return prod - 0x100000000 if prod & 0x80000000 else prod


def create_rng(seed: int = 20261124) -> Callable[[], float]:
    state = seed & 0xFFFFFFFF

    def next_rand() -> float:
        nonlocal state
        state = (state + 0x6D2B79F5) & 0xFFFFFFFF
        t = imul32(state ^ ((state >> 15) & 0xFFFFFFFF), 1 | state) & 0xFFFFFFFF
        t = (t ^ (t + imul32(t ^ ((t >> 7) & 0xFFFFFFFF), 61 | t))) & 0xFFFFFFFF
        return ((t ^ ((t >> 14) & 0xFFFFFFFF)) & 0xFFFFFFFF) / 4294967296

    return next_rand


@pytest.fixture
def calc(page: Page, request: pytest.FixtureRequest):
    login_as_alice(page)
    calculator = CalculatorPage(page)
    calculator.goto()

    yield calculator

    failed = False
    if hasattr(request.node, "rep_call") and request.node.rep_call.failed:
        failed = True
    elif hasattr(request.node, "rep_setup") and request.node.rep_setup.failed:
        failed = True

    if failed:
        screenshot = page.screenshot(full_page=True)
        try:
            import allure  # type: ignore

            allure.attach(
                screenshot,
                name="failure-screenshot",
                attachment_type=allure.attachment_type.PNG,
            )
        except ImportError:
            pass


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    outcome = yield
    rep = outcome.get_result()
    setattr(item, f"rep_{rep.when}", rep)


def _attach_json(name: str, payload: dict) -> None:
    try:
        import allure  # type: ignore

        allure.attach(
            json.dumps(payload, ensure_ascii=False, indent=2),
            name=name,
            attachment_type=allure.attachment_type.JSON,
        )
    except ImportError:
        pass


def test_basic_operations_and_rounding(calc: CalculatorPage) -> None:
    """คำนวณบวก ลบ คูณ หาร และปัดทศนิยมตามเคสที่กำหนด"""
    cases = [
        {"a": 0, "op": "+", "b": 0, "expected": "0"},
        {"a": 12, "op": "+", "b": 25, "expected": "37"},
        {"a": 50, "op": "-", "b": 18, "expected": "32"},
        {"a": 12, "op": "-", "b": 25, "expected": "-13"},
        {"a": 8, "op": "*", "b": 7, "expected": "56"},
        {"a": 99, "op": "*", "b": 99, "expected": "9801"},
        {"a": 10, "op": "/", "b": 4, "expected": "2.5"},
        {"a": 1, "op": "/", "b": 3, "expected": "0.33"},
    ]

    for item in cases:
        a, op, b, expected = item["a"], item["op"], item["b"], item["expected"]
        calc.calculate(a, op, b)
        try:
            calc.expect_result(expected)
        except AssertionError:
            snap = calc.get_snapshot()
            _attach_json(f"case-{a}-{b}", {"item": item, "snap": snap})
            raise


def test_division_by_zero_error(calc: CalculatorPage) -> None:
    """แสดงข้อความ error เมื่อหารด้วยศูนย์หรือใช้ศูนย์ในการหาร"""
    zero_division_cases = [
        {"a": 25, "b": 0},
        {"a": 0, "b": 0},
    ]

    for case in zero_division_cases:
        a, b = case["a"], case["b"]
        calc.calculate(a, "/", b)
        try:
            calc.expect_error()
        except AssertionError:
            snap = calc.get_snapshot()
            _attach_json(f"div-zero-{a}-{b}", {"a": a, "op": "/", "b": b, "snap": snap})
            raise


def test_clear_resets_result_and_error(calc: CalculatorPage) -> None:
    """ล้างค่าผลลัพธ์และข้อความ error ได้เมื่อกดปุ่ม Clear"""
    calc.calculate(15, "+", 30)
    calc.expect_result("45")
    calc.clear()
    expect(calc.error_display).to_be_empty()

    calc.calculate(10, "/", 0)
    calc.expect_error()
    calc.clear()
    expect(calc.error_display).to_be_empty()


def test_seeded_random_ui_stability(calc: CalculatorPage) -> None:
    """สุ่มทดสอบตัวเลข 0-99 แบบคงที่เพื่อตรวจความเสถียรของ UI"""
    rng = create_rng()
    ops = list(OPERATORS.keys())
    sample_count = 50

    for i in range(sample_count):
        a = int(rng() * 100)
        b = int(rng() * 100)
        op = ops[int(rng() * len(ops))]

        calc.calculate(a, op, b)
        try:
            if op == "/" and b == 0:
                calc.expect_error()
            else:
                expect(calc.error_display).to_be_empty()
                expect(calc.result_display).not_to_be_empty()
        except AssertionError:
            snap = calc.get_snapshot()
            _attach_json(
                f"random-step-{i + 1}",
                {"step": i + 1, "a": a, "op": op, "b": b, "snap": snap},
            )
            raise