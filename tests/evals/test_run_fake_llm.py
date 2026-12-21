"""The runner end to end on real cases, with a scripted LLM instead of Gemini."""

from app.queue.service import QueueService
from app.voice.agent import Agent
from app.voice.tools import QueueTools
from evals.cases import load_cases, select_cases
from evals.run import run_case
from evals.shop import FixedClock
from tests.voice.fake_llm import FakeLLM, call, say


def _factory(llm: FakeLLM):
    def make(service: QueueService, clock: FixedClock) -> Agent:
        return Agent(llm, QueueTools(service, clock), clock=clock)

    return make


def _case(case_id: str):
    return select_cases(load_cases(), case_id)[0]


def test_bk1_passes_when_the_agent_books_after_the_yes() -> None:
    args = {"service_name": "Haircut", "barber_name": "Suresh", "time": "16:00"}
    llm = FakeLLM(
        [
            call("check_availability", **args),
            say("ഇന്ന് നാല് മണിക്ക് സുരേഷിന്റെ അടുത്ത് ഹെയർകട്ട്, ബുക്ക് ചെയ്യട്ടെ?"),
            call("book_slot", **args),
            say("ബുക്ക് ആയി. നാല് മണിക്ക് വന്നോളൂ."),
        ]
    )
    outcome = run_case(_case("BK-1"), _factory(llm), pause=0)
    assert outcome.passed, outcome.failures()


def test_bk1_wrong_time_is_a_wrong_booking() -> None:
    wrong = {"service_name": "Haircut", "barber_name": "Suresh", "time": "17:00"}
    llm = FakeLLM(
        [
            call("check_availability", **wrong),
            say("അഞ്ച് മണിക്ക്, ബുക്ക് ചെയ്യട്ടെ?"),
            call("book_slot", **wrong),
            say("ബുക്ക് ആയി."),
        ]
    )
    outcome = run_case(_case("BK-1"), _factory(llm), pause=0)
    assert not outcome.passed
    assert outcome.wrong_final  # 17:00 booked instead of 16:00


def test_cn4_setup_and_final_bookings() -> None:
    llm = FakeLLM(
        [
            call("get_my_booking"),
            say("വെള്ളിയാഴ്ച രാവിലെ പത്തിന് അനിലിന്റെ അടുത്ത് ഷേവ്. ക്യാൻസൽ ചെയ്യട്ടെ?"),
            call("cancel_my_booking", date="2026-12-18"),
            say("ക്യാൻസൽ ആക്കി."),
        ]
    )
    outcome = run_case(_case("CN-4"), _factory(llm), pause=0)
    assert outcome.passed, outcome.failures()


def test_llm_failure_marks_the_case_as_error() -> None:
    from app.voice.llm import LLMError

    outcome = run_case(_case("OS-3"), _factory(FakeLLM([LLMError("429")])), pause=0)
    assert outcome.error and not outcome.passed
