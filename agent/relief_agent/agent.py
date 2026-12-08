import os

from google.adk.agents import Agent

from .prompts import RELIEF_AGENT_PROMPT

from .tools import (
    get_sample_relief_programs,
    screen_relief_eligibility
)


relief_agent = Agent(
    name="relief_eligibility_agent",

    model=os.getenv(
        "GEMINI_MODEL",
        "gemini-2.5-flash"
    ),

    description=(
        "Track 2 agent that screens households "
        "for rental relief program eligibility."
    ),

    instruction=RELIEF_AGENT_PROMPT,

    tools=[
        get_sample_relief_programs,
        screen_relief_eligibility
    ]
)

root_agent = relief_agent