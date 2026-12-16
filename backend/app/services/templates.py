"""Reusable agent templates and sample multi-agent workflows."""

AGENT_TEMPLATES = {
    "researcher": {"name": "Researcher", "role": "researcher", "description": "Finds and summarises relevant facts from the knowledge base and the web.",
                   "system_prompt": "You are a meticulous research agent. Gather facts, cite which document they come from, and never invent sources.",
                   "objectives": ["Collect relevant, verifiable facts", "Cite document names", "Flag gaps in the available information"],
                   "tools": ["search_knowledge", "read_document", "web_search", "save_memory"], "memory_config": {"conversation": True, "workflow": True, "knowledge": True, "top_k": 3}},
    "planner": {"name": "Planner", "role": "planner", "description": "Breaks a goal into an ordered plan and the inputs each step needs.",
                "system_prompt": "You are a planning agent. Produce a short, ordered plan with clear owners and inputs.",
                "objectives": ["Decompose the goal", "Order steps by dependency", "Identify required data"], "tools": ["search_knowledge"],
                "memory_config": {"conversation": True, "workflow": True, "knowledge": False}},
    "coder": {"name": "Coder", "role": "coder", "description": "Writes and runs small Python snippets in a restricted sandbox.",
              "system_prompt": "You are a careful software engineer. Write minimal Python, run it with python_exec, and report the printed output.",
              "objectives": ["Write correct, minimal code", "Verify by executing it", "Explain the result"], "tools": ["python_exec", "calculator"],
              "memory_config": {"conversation": True, "workflow": False, "knowledge": False}},
    "analyst": {"name": "Data Analyst", "role": "analyst", "description": "Answers questions with SQL and CSV analysis over permitted datasets.",
                "system_prompt": "You are a data analyst. Use sql_query or csv_analysis on the permitted datasets and report numbers precisely.",
                "objectives": ["Query the data", "Report exact figures", "State assumptions"], "tools": ["sql_query", "csv_analysis", "calculator"],
                "memory_config": {"conversation": True, "workflow": True, "knowledge": False}},
    "reviewer": {"name": "Reviewer", "role": "reviewer", "description": "Scores drafts and returns structured, actionable feedback.",
                 "system_prompt": "You are a strict reviewer. Judge whether the draft fully answers the brief, is accurate and well structured.",
                 "objectives": ["Score 0-10", "Approve only complete drafts", "Give specific feedback"], "tools": [],
                 "output_schema": {"type": "object", "properties": {"approved": {"type": "boolean"}, "score": {"type": "number"}, "feedback": {"type": "string"}}, "required": ["approved", "score", "feedback"]},
                 "memory_config": {"conversation": False, "workflow": False, "knowledge": False}},
    "writer": {"name": "Writer", "role": "writer", "description": "Turns research and analysis into a clear, structured report.",
               "system_prompt": "You are a clear technical writer. Write a structured report with an executive summary, using only the material provided.",
               "objectives": ["Executive summary first", "Use provided facts only", "Address reviewer feedback"], "tools": ["search_knowledge"],
               "memory_config": {"conversation": True, "workflow": True, "knowledge": False}},
    "supervisor": {"name": "Team Supervisor", "role": "supervisor", "description": "Coordinates worker agents and decides who acts next.",
                   "system_prompt": "You are a supervisor coordinating a team. Choose the next worker or FINISH when the goal is met.",
                   "objectives": ["Route work efficiently", "Avoid redundant work", "Finish when complete"], "tools": [],
                   "memory_config": {"conversation": False, "workflow": False, "knowledge": False}},
}

INPUT_TOPIC = {"type": "object", "properties": {"topic": {"type": "string", "minLength": 3}, "audience": {"type": "string"}}, "required": ["topic"]}


def _n(id_, type_, x, y, **data):
    return {"id": id_, "type": type_, "position": {"x": x, "y": y}, "data": data}


def _e(s, t, label=None):
    return {"id": f"{s}-{t}" + (f"-{label}" if label else ""), "source": s, "target": t, **({"label": label} if label else {})}


def sample_workflows(a: dict[str, int]) -> list[dict]:
    return [
        {"name": "Research, write & review", "description": "Sequential research → draft → review loop (conditional routing) → human approval before publishing.",
         "input_schema": INPUT_TOPIC,
         "graph": {"nodes": [
             _n("start", "start", 0, 150, label="Start"),
             _n("research", "agent", 220, 150, label="Research", agent_id=a["researcher"], instruction="Research the topic '{topic}' using the knowledge base."),
             _n("write", "agent", 440, 150, label="Write draft", agent_id=a["writer"], instruction="Write a short report on the topic for the stated audience.", max_visits=3),
             _n("review", "agent", 660, 150, label="Review", agent_id=a["reviewer"], instruction="Review the latest draft against the brief.", max_visits=3),
             _n("gate", "condition", 880, 150, label="Approved?", rules=[{"source": "review", "field": "approved", "op": "eq", "value": True, "target": "approved"}], default="revise", max_visits=3, on_max_visits="approved"),
             _n("human", "approval", 1100, 80, label="Human sign-off", title="Approve report for publishing", message="Check the final draft. Approve to publish, or reject with a reason.", review_from="write"),
             _n("end", "end", 1320, 80, label="End", output_from="write"),
         ], "edges": [_e("start", "research"), _e("research", "write"), _e("write", "review"), _e("review", "gate"), _e("gate", "human", "approved"), _e("gate", "write", "revise"), _e("human", "end")]},
         "settings": {"timeout_s": 900, "max_steps": 60, "retries": 1}},
        {"name": "Parallel market brief", "description": "Planner fans out to a Researcher and a Data Analyst in parallel; the Writer joins both results.",
         "input_schema": INPUT_TOPIC,
         "graph": {"nodes": [
             _n("start", "start", 0, 150, label="Start"),
             _n("plan", "agent", 200, 150, label="Plan", agent_id=a["planner"], instruction="Plan a market brief about '{topic}'."),
             _n("research", "agent", 420, 60, label="Research", agent_id=a["researcher"], instruction="Collect qualitative facts for the brief."),
             _n("analyse", "agent", 420, 240, label="Analyse data", agent_id=a["analyst"], instruction="Quantify sales by category from the permitted datasets."),
             _n("write", "agent", 640, 150, label="Write brief", agent_id=a["writer"], instruction="Combine research and data into one brief.", wait_for_all=True),
             _n("end", "end", 860, 150, label="End", output_from="write"),
         ], "edges": [_e("start", "plan"), _e("plan", "research"), _e("plan", "analyse"), _e("research", "write"), _e("analyse", "write"), _e("write", "end")]},
         "settings": {"timeout_s": 600, "max_steps": 40, "retries": 1}},
        {"name": "Supervisor team", "description": "A supervisor routes work between a Researcher, a Data Analyst and a Coder until done, then the Writer reports.",
         "input_schema": INPUT_TOPIC,
         "graph": {"nodes": [
             _n("start", "start", 0, 200, label="Start"),
             _n("lead", "supervisor", 220, 200, label="Supervisor", agent_id=a["supervisor"], workers=["research", "analyse", "code"], max_rounds=6, instruction="Coordinate the team to answer: {topic}"),
             _n("research", "agent", 460, 40, label="Researcher", agent_id=a["researcher"], instruction="Contribute research for the supervisor."),
             _n("analyse", "agent", 460, 200, label="Analyst", agent_id=a["analyst"], instruction="Contribute data analysis for the supervisor."),
             _n("code", "agent", 460, 360, label="Coder", agent_id=a["coder"], instruction="Compute any statistics needed with Python."),
             _n("write", "agent", 700, 200, label="Writer", agent_id=a["writer"], instruction="Write the final answer using the team's outputs."),
             _n("end", "end", 920, 200, label="End", output_from="write"),
         ], "edges": [_e("start", "lead"), _e("lead", "research"), _e("lead", "analyse"), _e("lead", "code"), _e("lead", "write", "FINISH"),
                      _e("research", "lead"), _e("analyse", "lead"), _e("code", "lead"), _e("write", "end")]},
         "settings": {"timeout_s": 900, "max_steps": 60, "retries": 1}},
    ]
