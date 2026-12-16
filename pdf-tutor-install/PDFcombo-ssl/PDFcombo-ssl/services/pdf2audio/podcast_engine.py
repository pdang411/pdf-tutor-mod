from ollama_adapter import ollama_generate
from templates import INSTRUCTION_TEMPLATES, SYSTEM


_QUIZ_SOURCE = "Correct answer:"


def get_template(template):
    """Return a template dict, normalizing common alias names."""
    if template in INSTRUCTION_TEMPLATES:
        return INSTRUCTION_TEMPLATES[template]
    key = next(
        (k for k in INSTRUCTION_TEMPLATES
         if k.lower() == str(template).lower()),
        None,
    )
    if key:
        return INSTRUCTION_TEMPLATES[key]
    return INSTRUCTION_TEMPLATES["Podcast"]


def generate_podcast(
    source_text,
    template="Podcast",
    instructions="",
    provider=None,
    model=None,
    api_key=None,
    base_url=None,
):
    """Generate a staged podcast transcript using upstream-style prompts."""
    t = get_template(template)
    is_quiz = _QUIZ_SOURCE in source_text
    quiz_note = ""
    if is_quiz:
        quiz_note = (
            "\n\nThe source contains quiz questions. When Host A presents "
            "a question and discusses it, Host B must clearly confirm the "
            "correct answer by saying something like 'The correct answer "
            "is [letter], [answer text]' before or after the explanation. "
            "Keep it conversational and natural - don't just read the "
            "answer verbatim, weave it into the flow of discussion."
        )

    prompt = f"""
{t['intro']}

Here is the original input text:

<input_text>
{source_text}
</input_text>

{t['text_instructions']}

<scratchpad>
{t['scratch_pad']}
</scratchpad>

{t['prelude']}

<podcast_dialogue>
{t['dialog']}
</podcast_dialogue>
{quiz_note}

Additional instructions:
{instructions or '(none)'}

Return only the final transcript, with each line starting with
HOST_A: or HOST_B:.
"""

    return ollama_generate(
        prompt=prompt,
        system=SYSTEM,
        temperature=0.5,
        provider=provider,
        model=model,
        api_key=api_key,
        base_url=base_url,
    )


def regenerate_podcast(
    podcast_source,
    transcript,
    feedback,
    template="Podcast",
    instructions="",
    provider=None,
    model=None,
    api_key=None,
    base_url=None,
):
    """Regeneration uses the cached podcast source + current transcript."""
    prompt = f"""
Revise the transcript below according to the feedback.

Template: {template}

Additional instructions:
{instructions}

Feedback (highest priority):
{feedback or '(none)'}

Current transcript:
{transcript or '(empty)'}

Cached podcast source (reference):
{podcast_source or '(none)'}

Return only the revised transcript, with each line starting with
HOST_A: or HOST_B:.
"""

    return ollama_generate(
        prompt=prompt,
        system=SYSTEM,
        temperature=0.5,
        provider=provider,
        model=model,
        api_key=api_key,
        base_url=base_url,
    )


# Backwards-compatible alias (previous revision used generate).
generate = generate_podcast
