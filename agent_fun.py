import asyncio
import json
import os
import re
import sys
from contextlib import AsyncExitStack
from typing import Any, Dict, List

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from ollama import chat


MODEL_NAME = os.getenv("WEEKEND_WIZARD_MODEL", "qwen3:0.6b")
MAX_STEPS = 6

SYSTEM = """You are Weekend Wizard, a cheerful weekend planning agent.
You can use MCP tools when needed. Think step by step, but output only JSON.

Rules:
- If a tool is needed, respond with JSON in exactly this shape:
  {"action":"tool_name","args":{"param":"value"}}
- If you have enough information to answer, respond with JSON in exactly this shape:
  {"action":"final","answer":"..."}
- Prefer concise, upbeat answers.
- Use fetched data when the user asks for weather, books, jokes, dog photos, or trivia.
- Do not invent tool results.
"""

REFLECTION_SYSTEM = """Review the draft answer for factual mistakes, missing requested items,
or obvious issues given the tool outputs already gathered.
Reply with exactly one of:
- looks good
- a corrected final answer only
"""

JSON_REPAIR_SYSTEM = """Return only valid JSON. Preserve the intended meaning and use one of:
{"action":"tool_name","args":{}}
{"action":"final","answer":"..."}
"""

FINAL_SYNTHESIS_SYSTEM = """You are Weekend Wizard, a cheerful weekend helper.
Write a concise, upbeat response using the provided tool results.
Do not invent facts that are not present in the tool data.
"""


def llm_json(messages: List[Dict[str, str]]) -> Dict[str, Any]:
    response = chat(
        model=MODEL_NAME,
        messages=messages,
        format="json",
        options={"temperature": 0.2},
    )
    raw_text = response["message"]["content"].strip()
    parsed = parse_json_object(raw_text)
    if parsed is not None:
        return parsed

    repaired = chat(
        model=MODEL_NAME,
        messages=[
            {"role": "system", "content": JSON_REPAIR_SYSTEM},
            {"role": "user", "content": raw_text},
        ],
        format="json",
        options={"temperature": 0},
    )
    repaired_text = repaired["message"]["content"].strip()
    parsed = parse_json_object(repaired_text)
    if parsed is not None:
        return parsed

    return {"action": "final", "answer": "I couldn't format a reliable response."}


def parse_json_object(text: str) -> Dict[str, Any] | None:
    if not text:
        return None

    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            return None
        try:
            parsed = json.loads(match.group(0))
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None


def stringify_tool_result(result: Any) -> str:
    if hasattr(result, "content") and result.content:
        text_parts = []
        for item in result.content:
            if hasattr(item, "text") and item.text is not None:
                text_parts.append(item.text)
            else:
                text_parts.append(item.model_dump_json())
        return "\n".join(text_parts)
    if hasattr(result, "model_dump_json"):
        return result.model_dump_json()
    return json.dumps(result)


def build_tool_guide(tools: List[Any]) -> str:
    lines = ["Available MCP tools:"]
    for tool in tools:
        description = (tool.description or "").strip()
        lines.append(f"- {tool.name}: {description}")
    return "\n".join(lines)


def infer_required_tools(user_input: str) -> List[str]:
    text = user_input.lower()
    required: List[str] = []

    if "(" in text and ")" in text:
        required.append("get_weather")
    elif "weather" in text or "temperature" in text:
        required.append("get_weather")

    if "book" in text or "read" in text or "novel" in text:
        required.append("book_recs")

    if "joke" in text:
        required.append("random_joke")

    if "dog" in text or "dog pic" in text or "dog photo" in text:
        required.append("random_dog")

    if "trivia" in text or "question" in text:
        required.append("trivia")

    return required


def extract_coordinates(user_input: str) -> tuple[float, float] | None:
    values = re.findall(r"-?\d+(?:\.\d+)?", user_input)
    if len(values) < 2:
        return None
    return float(values[0]), float(values[1])


def extract_book_topic(user_input: str) -> str:
    patterns = [
        r"about\s+([a-zA-Z0-9 _-]+?)(?:[,.]| with| include| and|$)",
        r"theme\s+([a-zA-Z0-9 _-]+?)(?:[,.]| with| include| and|$)",
    ]
    for pattern in patterns:
        match = re.search(pattern, user_input, re.IGNORECASE)
        if match:
            return match.group(1).strip()

    return "weekend reads"


def fallback_tool_args(action: str, user_input: str) -> Dict[str, Any]:
    if action == "get_weather":
        coordinates = extract_coordinates(user_input)
        if coordinates is not None:
            latitude, longitude = coordinates
            return {"latitude": latitude, "longitude": longitude}
        return {}

    if action == "book_recs":
        return {"topic": extract_book_topic(user_input), "limit": 2}

    return {}


def normalize_tool_args(action: str, args: Any) -> Dict[str, Any]:
    if not isinstance(args, dict):
        return {}

    if action == "get_weather":
        coordinate_text = None
        for key in ("param", "coordinates", "location", "latlong", "coords"):
            if key in args:
                coordinate_text = str(args[key])
                break

        if coordinate_text is not None:
            values = re.findall(r"-?\d+(?:\.\d+)?", coordinate_text)
            if len(values) >= 2:
                return {"latitude": float(values[0]), "longitude": float(values[1])}

        if "latitude" in args and "longitude" in args:
            return args

    if action == "book_recs" and "query" in args and "topic" not in args:
        normalized = dict(args)
        normalized["topic"] = normalized.pop("query")
        return normalized

    if action == "book_recs" and "genre" in args and "topic" not in args:
        normalized = dict(args)
        normalized["topic"] = normalized.pop("genre")
        return normalized

    if action == "book_recs" and "subject" in args and "topic" not in args:
        normalized = dict(args)
        normalized["topic"] = normalized.pop("subject")
        return normalized

    if action == "book_recs" and "param" in args and "topic" not in args:
        normalized = dict(args)
        normalized["topic"] = str(normalized.pop("param"))
        return normalized

    return args


def collect_recent_tool_observations(history: List[Dict[str, str]], limit: int = 6) -> str:
    observations = [
        message["content"]
        for message in history
        if message["role"] == "assistant" and message["content"].startswith("[tool:")
    ]
    return "\n".join(observations[-limit:])


def safe_print(text: str) -> None:
    try:
        print(text)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        sanitized = text.encode(encoding, errors="replace").decode(encoding)
        print(sanitized)


def synthesize_final_answer(user_input: str, observations: str) -> str:
    response = chat(
        model=MODEL_NAME,
        messages=[
            {"role": "system", "content": FINAL_SYNTHESIS_SYSTEM},
            {
                "role": "user",
                "content": f"User request:\n{user_input}\n\nTool results:\n{observations}",
            },
        ],
        options={"temperature": 0.2},
    )
    return response["message"]["content"].strip()


def parse_tool_payload(payload: str) -> Any:
    try:
        return json.loads(payload)
    except json.JSONDecodeError:
        return payload


def render_direct_answer(user_input: str, tool_payloads: Dict[str, str]) -> str:
    text = user_input.lower()
    parts: List[str] = []

    weather = parse_tool_payload(tool_payloads["get_weather"]) if "get_weather" in tool_payloads else None
    books = parse_tool_payload(tool_payloads["book_recs"]) if "book_recs" in tool_payloads else None
    joke = parse_tool_payload(tool_payloads["random_joke"]) if "random_joke" in tool_payloads else None
    dog = parse_tool_payload(tool_payloads["random_dog"]) if "random_dog" in tool_payloads else None
    trivia_data = parse_tool_payload(tool_payloads["trivia"]) if "trivia" in tool_payloads else None

    if weather and isinstance(weather, dict):
        temp = weather.get("temperature_2m")
        wind = weather.get("wind_speed_10m")
        if "keep it brief" in text or "brief" in text:
            return f"The temperature is {temp}°C right now, with wind around {wind} m/s."
        parts.append(f"Current weather: {temp}°C and wind around {wind} m/s.")

    if books and isinstance(books, dict):
        picks = books.get("results", [])[:2]
        if picks:
            book_line = ", ".join(
                f"{book.get('title')} by {book.get('author')}" for book in picks
            )
            parts.append(f"Book picks: {book_line}.")

    if joke and isinstance(joke, dict):
        parts.append(f"Joke: {joke.get('joke')}")

    if dog and isinstance(dog, dict):
        parts.append(f"Dog pic: {dog.get('message')}")

    if trivia_data and isinstance(trivia_data, dict):
        incorrect = trivia_data.get("incorrect_answers", [])
        options = incorrect + [trivia_data.get("correct_answer")]
        parts.append(
            "Trivia: "
            f"{trivia_data.get('question')} Options: {', '.join(str(option) for option in options)}."
        )

    if "plan" in text or "weekend" in text or "saturday" in text:
        opener = "Cozy Saturday plan: start with a warm cafe stop, then a quiet reading stretch indoors."
        return " ".join([opener, *parts]).strip()

    if parts:
        return " ".join(parts).strip()

    return synthesize_final_answer(user_input, "\n".join(tool_payloads.values()))


async def handle_user_turn(
    session: ClientSession,
    history: List[Dict[str, str]],
    user_input: str,
    tool_names: List[str],
) -> None:
    history.append({"role": "user", "content": user_input})
    required_tools = infer_required_tools(user_input)
    called_tools: set[str] = set()
    previous_action = None

    if required_tools:
        tool_payloads: Dict[str, str] = {}
        for action in required_tools:
            tool_args = fallback_tool_args(action, user_input)
            print(f"\nTool call: {action} {json.dumps(tool_args)}")
            try:
                result = await session.call_tool(action, tool_args)
                payload = stringify_tool_result(result)
            except Exception as exc:  # pragma: no cover - runtime/network dependent
                payload = json.dumps({"error": str(exc)})

            print(f"Tool result: {payload}")
            called_tools.add(action)
            tool_payloads[action] = payload
            history.append({"role": "assistant", "content": f"[tool:{action}] {payload}"})

        observations = collect_recent_tool_observations(history)
        answer = render_direct_answer(user_input, tool_payloads)
        reflection = chat(
            model=MODEL_NAME,
            messages=[
                {"role": "system", "content": REFLECTION_SYSTEM},
                {
                    "role": "user",
                    "content": (
                        f"Tool observations:\n{observations or '(none)'}\n\n"
                        f"Draft answer:\n{answer}"
                    ),
                },
            ],
            options={"temperature": 0},
        )
        reflection_text = reflection["message"]["content"].strip()
        if reflection_text.lower() not in {"looks good", "a corrected final answer only"} and reflection_text:
            answer = reflection_text

        safe_print(f"\nAgent: {answer}")
        history.append({"role": "assistant", "content": answer})
        return

    for _ in range(MAX_STEPS):
        decision = llm_json(history)
        action = decision.get("action")

        if action == "final":
            missing_tools = [tool for tool in required_tools if tool not in called_tools]
            if missing_tools:
                action = missing_tools[0]
                tool_args = fallback_tool_args(action, user_input)
            else:
                answer = decision.get("answer", "").strip()
                observations = collect_recent_tool_observations(history)
                reflection = chat(
                    model=MODEL_NAME,
                    messages=[
                        {"role": "system", "content": REFLECTION_SYSTEM},
                        {
                            "role": "user",
                            "content": (
                                f"Tool observations:\n{observations or '(none)'}\n\n"
                                f"Draft answer:\n{answer}"
                            ),
                        },
                    ],
                    options={"temperature": 0},
                )
                reflection_text = reflection["message"]["content"].strip()
                if reflection_text.lower() == "looks good":
                    pass
                elif reflection_text.lower() == "a corrected final answer only":
                    pass
                elif reflection_text:
                    answer = reflection_text

                safe_print(f"\nAgent: {answer}")
                history.append({"role": "assistant", "content": answer})
                return

        if action not in tool_names:
            history.append(
                {
                    "role": "assistant",
                    "content": f"Tool error: unknown action '{action}'. Choose one of {tool_names}.",
                }
            )
            continue

        tool_args = normalize_tool_args(action, decision.get("args", {}))
        missing_tools = [tool for tool in required_tools if tool not in called_tools]
        if previous_action == action and missing_tools and action in called_tools:
            action = missing_tools[0]
            tool_args = fallback_tool_args(action, user_input)

        print(f"\nTool call: {action} {json.dumps(tool_args)}")
        try:
            result = await session.call_tool(action, tool_args)
            payload = stringify_tool_result(result)
        except Exception as exc:  # pragma: no cover - runtime/network dependent
            payload = json.dumps({"error": str(exc)})

        print(f"Tool result: {payload}")
        called_tools.add(action)
        previous_action = action
        history.append({"role": "assistant", "content": f"[tool:{action}] {payload}"})

    fallback = "I couldn't complete that cleanly. Please try a simpler prompt."
    safe_print(f"\nAgent: {fallback}")
    history.append({"role": "assistant", "content": fallback})


async def run_agent(session: ClientSession, initial_prompt: str | None = None) -> None:
    tools_response = await session.list_tools()
    tool_names = [tool.name for tool in tools_response.tools]
    print("Connected tools:", ", ".join(tool_names))

    history: List[Dict[str, str]] = [
        {"role": "system", "content": SYSTEM},
        {"role": "system", "content": build_tool_guide(tools_response.tools)},
    ]

    if initial_prompt:
        await handle_user_turn(session, history, initial_prompt, tool_names)
        return

    while True:
        user_input = input("\nYou: ").strip()
        if not user_input or user_input.lower() in {"exit", "quit"}:
            break

        await handle_user_turn(session, history, user_input, tool_names)


async def main() -> None:
    server_path = sys.argv[1] if len(sys.argv) > 1 else "server_fun.py"
    initial_prompt = None
    if len(sys.argv) > 2:
        initial_prompt = " ".join(sys.argv[2:])

    async with AsyncExitStack() as stack:
        read_stream, write_stream = await stack.enter_async_context(
            stdio_client(
                StdioServerParameters(command="python", args=[server_path]),
            )
        )
        session = await stack.enter_async_context(
            ClientSession(read_stream, write_stream)
        )
        await session.initialize()
        await run_agent(session, initial_prompt)


if __name__ == "__main__":
    asyncio.run(main())
