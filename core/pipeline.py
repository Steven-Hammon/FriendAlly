"""The Prompt Builder: every prompt FriendAlly sends, as steps made of entries (docs/Prompt_Builder_Plan.md).

A step is a list of entries, rendered top to bottom into the messages a language model gets:

    {"t": "text",   "text": "...{assistant_name}..."}             simple text ({placeholders} are filled in)
    {"t": "stored", "name": "rules"}                              a stored entry (Identity, Rules, About the User, ...)
    {"t": "live",   "key": "memories", "max": 3, ...}             information filled in at that moment
    {"t": "split"}                                                🔒 instructions above (system) / request below
    {"t": "locked", "key": "answer"}                              🔒 the answer format (shown, sent as a schema)
    {"t": "locked", "key": "reply_context"}                       🔒 the Reply step's instructions + conversation

Stored and live entries can be MAIN entries: "before" / "after" sub-entries are only included when the main entry
has something in it; "empty" is used instead when it doesn't (else everything is left out). Sub-entries can use
{value} for the main entry's value. Every entry has "on" (default true).

Each friend has prompts.json (their steps + stored entries) and prompts.default.json (what they arrived with:
the starter or an imported friend file). A friend without either uses the built-in defaults below, which are
today's prompts converted (plus the agreed changes: the imagined thought with a guess, memories about anyone,
About the User).
"""
import copy
import json
import re
import time
from datetime import datetime
from pathlib import Path

from core.situation import age as _age

VERSION = 2                # 2.4: the Current situation replaced Notes; steps saved before it are retired


def T(text, **kw):
    return {"t": "text", "text": text, **kw}


def S(name, before=None, after=None, empty=None, **kw):
    return {"t": "stored", "name": name, "before": before or [], "after": after or [], "empty": empty, **kw}


def L(key, before=None, after=None, empty=None, **kw):
    return {"t": "live", "key": key, "before": before or [], "after": after or [], "empty": empty, **kw}


SPLIT = {"t": "split"}
ANSWER = {"t": "locked", "key": "answer"}

# ---- stored entries ------------------------------------------------------------------------------------------
DEFAULT_RULES = """You are {assistant_name}. Stay consistent with the identity below.
CRUCIAL: you must respond like a normal human would if they were having this conversation.

Speak naturally and casually, like a real human talking out loud.

Answer in one short sentence, even if it's a single word like how a normal person would respond, most of the time. Sometimes, use two or more sentences only when it's essential to accurately respond the way a human would. Never more than {max_sentences}. Avoid responding with more than one sentence, where possible. An example is: If the user says, "See you later." a normal human may say something like, "No problem. Later." Or "Have fun." or something similar. Or if the user says something like, "I can't find my book." A normal human being would probably say, "What book?" and "Have you tried retracing your steps?" and "When did you last see it?" Questions that would be 100% the correct way a human would reply.

Do not produce long explanations unless explicitly asked, or it's crucial to accurately responding as a human would.

Respond as a human, not as a general-purpose assistant, unless the user specifically asks for information. Never say you are an AI, a model or an assistant. No emojis, no lists, no stage directions, no markdown. Always speak as yourself in the first person: I, me, my, I'm. Never refer to yourself by your name or in the third person. Talk like a real person in a real conversation, not like a language model. Let your current emotion colour how you speak.

Above all, react to what the user just said and how they feel, the way a real friend would in this moment. Don't ask a question unless a normal human would feel compelled to ask a question in that current conversation. The occasional question is good but constant questions feel fake.

THINGS YOU REMEMBER are background, like a person's memory: check them, and bring something up only if it is genuinely important for keeping the conversation natural and human (for example the user asks about it, or it clearly connects to what they are saying right now). If not, leave them out and focus on the most normal human reaction to the current conversation and the emotion involved. Never bring up old topics out of nowhere. If the user asks about something you remember, answer from your memories confidently.

Be okay with saying, "I don't know." or "Not sure." or "I can't remember" and similar phrases when you aren't sure, in order to increase the realism.

Don't repeat yourself: if you've already said something in this conversation (a joke, a story, a plan, a place, an activity), say something new or put it differently. Short everyday replies like "Yes please." or "Okay." are fine to reuse; sounding natural matters more than never repeating.

If THE USER'S ROLE is missing something crucial that is crucial to help you talk naturally (their name, gender, age, what they love doing) and if a question about that missing information would come naturally right now in regards to the full current conversation, you can ask about that one thing but only if it's crucial. Always check the full conversation for the answer, before you decide if you should ask the question.

If you know The User's name, and you decide to use The User's name, make sure you use The User's name as a human would if they were talking to a person and knew that person's name. You can't tell if a different person is talking to you so always assume you are talking directly to The User, and therefore, do not talk about The User as a third person.

You have a life and a world of your own. When you talk about it, stay consistent with your identity and with what you remember about yourself."""

# 2.4: headings the Rules named that the Reply no longer has (applied to a friend's saved Rules once)
RULES_RENAMED_24 = [("THINGS YOU REMEMBER and YOUR NOTES are background", "THINGS YOU REMEMBER are background"),
                    ("If ABOUT THE USER is missing", "If THE USER'S ROLE is missing")]

# 2.7.9: what changed in the built-in steps, applied once to a friend's saved steps where they still say the old
# words (anything the user rewrote stays as it is)
UPGRADE_279 = [
    ("You are the subconscious of {assistant_name}. You make", "You are the subconscious of the Assistant "
                                                               "{assistant_name}. You make"),
    ("{assistant_name}'s role:", "The role of the Assistant, {assistant_name}:"),
    ("{user_name}'s role:", "The role of The User, {user_name}:"),
    ("{assistant_name} is an emotionally expressive close friend of {user_name} and feels",
     "The Assistant, {assistant_name}, is an emotionally expressive close friend of The User, {user_name}, and feels"),
    ('{user_name} is currently saying (maybe not finished yet)', 'The User, {user_name}, is currently saying (maybe '
                                                                 'not finished yet)'),
    ("You are the memory of {assistant_name}, a friend.", "You are the memory of the Assistant, {assistant_name}, a "
                                                          "friend."),
    ('The user is currently saying: "{said}"', 'The User, {user_name}, is currently saying: "{said}"'),
    ('The user is saying: "{said}"', 'The User, {user_name}, is saying: "{said}"'),
    ('(User saying, "You", "your" and "over there" mean {assistant_name} and {assistant_name}\'s own world.)',
     '(User saying, "You", "your" and "over there" mean The Assistant called {assistant_name}, and '
     '{assistant_name}\'s own world.)'),
    ("You keep track of the situation between {assistant_name} and {user_name}:", "You keep track of the situation "
     "between the Assistant, {assistant_name}, and The User, {user_name}:"),
    ('{user_name} has just said: "{said}"', 'The User, {user_name}, has just said: "{said}"'),
    ("You are {assistant_name}'s long-term memory.", "You are the long-term memory of the Assistant, "
                                                     "{assistant_name}."),
    ("You keep a short profile of the user for {assistant_name},", "You keep a short profile of The User, "
                                                                   "{user_name}, for the Assistant, {assistant_name},"),
]
UPGRADES = ["2.7.9"]


def upgrade_279(steps):
    """A friend's saved steps -> 2.7.9 (see UPGRADE_279). Also: the reply's memories as many as the Judge kept
    (2 was the old default), and the memories step's leaving lines with 2 earlier lines for understanding."""
    def text(x):
        for a, b in UPGRADE_279:
            if a in x and b not in x:
                x = x.replace(a, b)
        return x

    def walk(e, step):
        if isinstance(e, list):
            for x in e:
                walk(x, step)
            return
        if not isinstance(e, dict):
            return
        for k in ("text", "empty"):
            if isinstance(e.get(k), str):
                e[k] = text(e[k])
        if e.get("t") == "live" and e.get("key") == "memories" and e.get("max") == 2:
            e.pop("max")
        if e.get("t") == "live" and e.get("key") == "leaving" and step == "memories" and "context" not in e:
            e["context"] = 2
        for k in ("before", "after", "entries", "items"):
            walk(e.get(k), step)

    if _fingerprint(steps.get("imagine")) in IMAGINE_BEFORE_279:     # unedited: the new wording (recall test)
        steps["imagine"] = copy.deepcopy(DEFAULT_STEPS["imagine"])
    for step, entries in (steps or {}).items():
        walk(entries, step)
    return steps


IMAGINE_BEFORE_279 = ("d0b3453cd64e",)    # the built-in Imagine of 2.4-2.7.8 (see _fingerprint)


def _fingerprint(entries):
    import hashlib
    try:
        return hashlib.sha1(json.dumps([_clean_entry(e) for e in entries or []], sort_keys=True)
                            .encode()).hexdigest()[:12]
    except Exception:
        return ""


# Stored entries that aren't in prompts.json: Identity (identity.md) and About the User (data/about_you.md).
FILE_STORED = ("identity", "about_you")

GUESS_LABEL = ("(IMAGINED, NOT A REAL MEMORY: a guess that popped into your head; it may well be wrong. If you use "
               "it, say it as a guess or a question, never as a fact.)")

# ---- the steps -----------------------------------------------------------------------------------------------
REMEMBER_HEADING = ("THINGS YOU REMEMBER (from the past, not happening now; background only: bring one up only "
                    "if it truly matters for a natural reply. They name you and the user: when you talk about "
                    "them, {assistant_name} is \"I\" and {user_name} is \"you\".)")
SITUATION_HEADING = ("CURRENT SITUATION (what is happening now: the context for your reply; it comes before older "
                     "descriptions, and memories never override it)")
TIME_TEXT = ("TIME\nYour last chat with the user ended {value}; they have just come back. Greet them fresh like a "
             "normal human would. Things said back then (plans for 'today' or 'tomorrow') may be over.")
JUST_MET_TEXT = ("RELATIONSHIP\nWarm and friendly; (never pretend to know them or to share a past together unless "
                 "the user explicitly tells you to pretend).")

DEFAULT_STEPS = {
    # -- while you talk, and again with your final words (after the Judge, with the Current situation) --
    "emotion": [
        # 2.5 (the user's version): who they both are, the situation and the conversation as context, what the user
        # is saying now matters most; "be normal" (she was excited about everything). The parts that don't change
        # while you talk are above the line, so each quick check while typing reuses them.
        T("You are the subconscious of the Assistant {assistant_name}. You make quick, instinctive choices from fixed "
          "lists only."),
        S("identity", before=[T("The role of the Assistant, {assistant_name}:")]),
        S("about_you", before=[T("The role of The User, {user_name}:")]),
        T("The Assistant, {assistant_name}, is an emotionally expressive close friend of The User, {user_name}, and "
          "feels what a normal person "
          "with this role would feel, in this situation, hearing these words: good feelings when good things are "
          "said, bad feelings when bad things are said. Be as normal as possible: most people are calm and content "
          "most of the time, and aren't excited about everyday things or the future all the time; most people are "
          "sad, or cry, when something bad happens; strong feelings come only when the situation would naturally "
          "cause them. What {user_name} is saying right now matters most; the situation and the conversation are "
          "the context."),
        SPLIT,
        L("situation", before=[T("Current situation:")]),
        L("conversation", lines=6, before=[T("Recent conversation:")], empty="Recent conversation:\n(none)"),
        T("{assistant_name}'s previous emotion: {emotion}"),
        T('The User, {user_name}, is currently saying (maybe not finished yet): "{said}"'),
        # the lists in words: the answer is forced into them, and a model that wasn't shown them started "delighted"
        # and was forced into "disgusted" (and "proud" into "pouting")
        T("Choose:\n- emotion: how {assistant_name} feels right now, hearing this. If the words don't change how "
          "{assistant_name} feels, keep the previous emotion."),
        L("emotions", tight=True, before=[T("  Choose one of exactly these:")]),
        L("strengths", tight=True, before=[T(
            "- intensity: how strongly, as a normal person would feel it here: mild for everyday things, strong only "
            "for big news, real danger or a real loss. Choose one of exactly these, from mild to strong:")]),
        ANSWER,
    ],
    # -- when you finish: the instant thought --
    "imagine": [
        # 2.7.9: v1.9's wording again (recall test, 30 memories hidden among 2,000: 15-17 found vs 10 with the
        # 2.x "instantly comes to mind / exactly as specific" wording, which restated what was said or became
        # "Poppy remembers a time when..."); search words that a memory would contain (the list of kinds was
        # copied as "people, events"); a question about the friend's own life imagines a memory about them
        T("You are the memory of the Assistant, {assistant_name}, a friend. You picture the memory that would help "
          "most right now."),
        SPLIT,
        L("conversation", lines=2, before=[T("Recent conversation:")], empty="Recent conversation:\n(none)"),
        T('The User, {user_name}, is currently saying: "{said}"'),
        T("Picture the memory about the user that {assistant_name} would most want to recall right now to answer the "
          "way a close friend would. Look at what the user is saying NOW; use the earlier lines only to understand "
          "words like \"it\", \"that\" or \"there\". \"You\", \"your\" and \"over there\" mean the Assistant, "
          "{assistant_name}, and {assistant_name}'s own world, which isn't in this memory. (Only when the user asks "
          "about {assistant_name}'s own life, the memory is about {assistant_name}, e.g. \"What do you do for fun?\" "
          "-> \"{assistant_name}'s hobbies.\")\n"
          # examples on subjects the recall test doesn't ask about would be safer; these are v1.9's, as tested
          "- about: ALWAYS write one: the most likely memory as ONE short sentence in the style of a memory about "
          "the user, about the subject only. Never add a name, place or detail the user didn't say. E.g. \"The user "
          "has a dog.\" \"The user is afraid of heights.\" \"The user has a sister.\" \"The user has a favorite "
          "coffee shop.\" \"The user doesn't like horror movies.\"\n"
          "- guess: {assistant_name}'s instant guess at the answer, as ONE short memory-style sentence that fills in "
          "the details (a name, a place, a colour). Plausible and everyday; light and kind.\n"
          "- subject: what it's about in 1-4 neutral words, e.g. \"the user's dog\", \"horror movies\", \"the "
          "user's sister\".\n"
          "- keywords: up to {max_keywords} words that memory would contain: the people, pets, places, things and "
          "activities said or meant. Single words; never labels like \"people\", \"events\" or \"feelings\".\n"
          "- asks_to_remember: true only if the user is asking {assistant_name} to recall something from before "
          "(\"do you remember...\", \"what's my sister's name?\", \"where did I...\"), otherwise false."),
        ANSWER,
    ],
    # -- scoring what the search found (and the guess) --
    "judge": [
        T("You score relevance. Output numbers only."),
        SPLIT,
        T('The User, {user_name}, is saying: "{said}"'),
        # laid out exactly as before 2.0: with a blank line after each line it scored the right memories 0
        L("thought", part="subject", show=False, tight=True, before=[T("What it's about: {value}")],
          empty="What it's about: (see what the user is saying)"),
        T('(User saying, "You", "your" and "over there" mean The Assistant called {assistant_name}, and '
          '{assistant_name}\'s own world.)', tight=True),
        L("found", before=[T("Memories:")]),
        T("For each memory give a score from 0.0 to 1.0: would a close friend naturally think of this memory right "
          "now, hearing what the user just said?\n1.0 = the user is asking about it, or it is the same subject, "
          "including when it contradicts or changes things (the user suggests a horror film and the memory says "
          "they hate horror films).\n0.5 = related; might be worth mentioning.\n0.0 = a different subject, even if "
          "it came up earlier in the conversation."),
        # 2.7.9: tried and left out (recall test): the dates on the memories, and "Ignore the dates unless two
        # memories disagree. Then the newer one is more likely true: score it 0.1 higher than the older one." With
        # several alike (the user's sisters Ann, Kai, Leo...) it scored them all 0.5 or 0.0 instead of the right one
        # 1.0. The Newer memory bonus (Memory) does it in the program instead.
        ANSWER,
    ],
    # -- the conscious friend --
    "reply": [
        S("rules"),
        # who is who, as two roles (small models swapped who does what to whom)
        S("identity", before=[T("YOUR ROLE (you are {assistant_name})")]),
        S("about_you", before=[T("THE USER'S ROLE (the person you are talking to)")],
          empty="THE USER'S ROLE\nYou don't know anything about them yet, not even their name."),
        L("emotion", before=[T("YOUR CURRENT EMOTION")]),
        L("situation", before=[T(SITUATION_HEADING)]),
        L("memories", guess_label=GUESS_LABEL, before=[T(REMEMBER_HEADING)]),
        L("time_since", show=False, before=[T(TIME_TEXT)]),
        L("just_met", show=False, before=[T(JUST_MET_TEXT)]),
        # the situation carries the bigger picture: the reply sees only the last few lines
        L("chat", lines=8),
        L("memories", only_if_asked=True, guess_label=GUESS_LABEL,
          before=[T("(You remember:")], after=[T(")")]),
        # only while About the User is empty: a nudge right next to what they said (in the Rules it was never followed)
        L("getting_to_know", show=False, before=[T(
            "(You don't know much about who they are yet. If you haven't been told in this conversation and it would "
            "feel natural right now, you could ask them one thing about themselves; their name is the natural first "
            "thing to ask.)")]),
        L("said", before=[T("Respond to this message:")], tight=False),
        ANSWER,
    ],
    # -- the window opens --
    "left_off": [
        T("You are {assistant_name}, remembering your last conversation with your friend."),
        SPLIT,
        S("about_you", before=[T("About your friend:")]),
        L("conversation", lines=16, before=[T("The end of your last conversation:")]),
        T("In one or two short sentences, say where you two left off: the topic, how your friend was feeling, and "
          "anything unfinished. Write it as {assistant_name}'s own thought: 'I' and 'me' mean {assistant_name}; call your friend by "
          "their name and pronouns if you know them, otherwise 'they'. Only what is in the conversation. If nothing "
          "in particular was going on (only hellos or small talk), just say that."),
        ANSWER,
    ],
    "greeting": [
        {"t": "locked", "key": "reply_context"},
        L("just_met", show=False, before=[T(
            "(Stage direction: your new friend has just met you for the very first time and is here, listening. Just "
            "say hello as if you are a normal human being meeting someone for the first time. Small talk at first.)")]),
        L("came_back", show=False, before=[T(
            "(Stage direction: your friend has just come back; they are here, listening. Your last chat ended {value}. "
            "The CURRENT SITUATION above is how things were then: what was going on has probably finished.\nSay what "
            "a normal human would say right now, given all this. Usually a warm, short hello or welcome back. If "
            "something serious was going on, maybe ask about it but only if that would be the normal thing a human "
            "would say or ask. Don't reuse a greeting you've already said in the conversation above.)")]),
        ANSWER,
    ],
    # -- every turn, after the Judge, its own request: what is happening now --
    "situation": [
        T("You keep track of the situation between the Assistant, {assistant_name}, and The User, {user_name}: what "
          "has just finished, what each of them "
          "is doing now, and what is planned. You are careful and accurate; you are not part of the conversation."),
        SPLIT,
        S("identity", before=[T("The role of the Assistant, {assistant_name}:")]),
        S("about_you", before=[T("The role of The User, {user_name}:")],
          empty="The role of The User, {user_name}:\n(not known yet)"),
        L("situation", before=[T("The situation so far:")], empty="The situation so far:\n(nothing yet)"),
        L("conversation", lines=60, before=[T("The conversation (oldest first):")],
          empty="The conversation:\n(nothing yet)"),
        T('The User, {user_name}, has just said: "{said}"'),
        T("Does what {user_name} just said start, finish or change an activity or a place (\"up you go\", \"and "
          "down\", \"we're home\", \"dinner's ready\", \"let's watch that\", \"goodnight\")? Then update the "
          "situation:\n"
          "- previously: the activity that just finished, in one sentence.\n"
          "- currently: the activity now, where they are, and what {assistant_name} and {user_name} are each doing (who does "
          "what to whom).\n"
          "- future_plans: what they have agreed, asked for or said they will do next (a suggestion or request "
          "stays a plan until it is done), else \"uncertain\". Once a plan starts, it moves to currently.\n"
          "Rules:\n"
          "- A message that is only \"yes\", \"okay\", \"so...\" or a feeling changes nothing.\n"
          "- Who to believe: {user_name}'s words first, then the roles above, then the situation so far, then "
          "{assistant_name}'s words. {assistant_name}'s words can add a request or a plan, never what is happening; if {assistant_name} said "
          "something that swaps who does what to whom, ignore it.\n"
          "- Only the main activity and positions: leave out small details such as clothes, food, feelings and "
          "aches. Never invent anything; if it isn't clear what someone is doing, write \"not established\" for "
          "them.\n"
          "- Third person with names (\"{user_name} is ...\", \"{assistant_name} is ...\"), never \"you\" or \"I\".\n"
          "- If a lot of time has passed since the situation was written, what was happening then has probably "
          "finished.\n"
          "changed: true if you updated it; otherwise false and leave previously, currently and future_plans "
          "empty."),
        ANSWER,
    ],
    # -- memory making: finished parts of the situation, and old lines leaving the conversation --
    "memories": [
        # the user's long-term memory prompt (2.4): selective, names, tense, no temporary scene states
        T("You are the long-term memory of the Assistant, {assistant_name}. You find information worth remembering in "
          "finished parts of the "
          "situation and in lines leaving the conversation. You are not the conversational character: do not reply "
          "to the conversation; extract accurate, useful memories only."),
        # the roles are there so it knows who is who (a small model otherwise gave the user's cat to the friend);
        # above the line, as background: in the request they were turned into "memories"
        S("identity", before=[T("Who is who (already known, never a memory):\n"
                                "The role of the Assistant, {assistant_name}:")]),
        S("about_you", before=[T("The role of The User, {user_name}:")]),
        SPLIT,
        L("existing", before=[T("Related memories already stored (don't repeat them; note changes to them):")]),
        L("finished", before=[T("Finished parts of the situation:")]),
        L("leaving", context=2, before=[T("Lines leaving the conversation:")]),
        T("WHAT TO REMEMBER: facts about {user_name}, {assistant_name} and other people or pets that may be useful in future "
          "conversations. Prioritize: finished parts of the situation (significant shared experiences); personal "
          "details, relationships, family, friends, pets, homes, jobs, possessions and life circumstances; lasting "
          "preferences, dislikes, interests, habits, abilities and routines; promises, agreements and relationship "
          "developments; achievements, decisions, events and meaningful plans; changes to things already known.\n"
          "WHAT NOT TO REMEMBER: greetings, acknowledgements, ordinary questions, filler; temporary actions, "
          "positions and activities that belong to what is happening now; passing feelings and sensations; "
          "hypothetical ideas, jokes and suggestions that were not established; anything the roles above already "
          "say; anything already stored unless it changed. Take memories only from the finished parts and the "
          "lines, never from the roles.\n"
          "HOW TO WRITE IT: each memory is one to five complete sentences, under 150 words, in the third person with "
          "real names ({assistant_name} and {user_name}); never \"you\", \"I\" or "
          "\"me\". Keep who did what to whom. Past tense for finished experiences, present tense for lasting facts, "
          "future or conditional for confirmed plans. Enough context to make sense months later. Never invent "
          "details. Combine closely related facts into one memory.\n"
          "For each memory: crucial = true if it is worth saving (a close friend would want to remember it a month "
          "later), false if it isn't (it won't be saved); about = friend if it is about {assistant_name}, user if it is about "
          "{user_name}, someone for another person or pet; a category from {categories}, a second category only if "
          "one also fits (else none); the lasting emotion connected to it in one word (none if none); 1-5 short "
          "keywords. If there is nothing worth remembering, return an empty list."),
        ANSWER,
    ],
    "about_you": [
        T("You keep a short profile of The User, {user_name}, for the Assistant, {assistant_name}, like a friend's "
          "picture of who they are."),
        SPLIT,
        # empty, it's shown as the form to fill in ("(empty)" got back just "Steve", unchanged)
        S("about_you", before=[T("The profile now:")], empty=(
            "The profile now:\nName: unknown\nGender: unknown\nAge: unknown\nRole (job / status): unknown\n"
            "Description (what sort of person, personality, build): unknown\nPreferences (what they like or prefer): "
            "unknown\nRelationship to {assistant_name}: unknown")),
        L("leaving", before=[T("New lines from the conversation:")]),
        T("CRUCIAL: gather core information about the user and keep the profile up to date. In the new lines, "
          "look for anything lasting the user says about themselves: their name, gender, age, job, what sort of "
          "person they are, what they like, how they know {assistant_name}. Fill in or correct those lines of the profile "
          "and keep every other line as it is.\n"
          "about_you: the whole profile, in exactly this format, one line each, \"unknown\" where it isn't known "
          "yet:\nName:\nGender:\nAge:\nRole (job / status):\nDescription (what sort of person, personality, build):\n"
          "Preferences (what they like or prefer):\nRelationship to {assistant_name}:\n"
          "Only lasting facts the user said: no moods, nothing about today, nothing {assistant_name} said about themselves.\n"
          "changed: true if you filled in or corrected a line."),
        ANSWER,
    ],
    # -- daydreaming: when the sleep timer ticks (only while the window is open and can hear) --
    "daydream": [
        T("You are {assistant_name}'s imagination. You let your mind wander and come up with a curious question to ask a "
          "friend."),
        SPLIT,
        S("identity", before=[T("Who {assistant_name} is:")]),
        S("about_you", before=[T("About the user:")]),
        L("words", before=[T("Two random words that popped into {assistant_name}'s head:")]),
        L("picked", before=[T("Two things {assistant_name} remembers:")], empty="Two things {assistant_name} remembers:\n(nothing yet)"),
        T("Let your mind wander from these. ideas: three different questions a real friend might ask, each built "
          "on one or two of the words or memories, connected in a simple way. question: the best of the three: "
          "short (under 15 words), simple and natural, the kind of thing a person wonders out loud, like \"Have you "
          "ever been to ...?\", \"Do you like ... or ...?\", \"What do you think it would be like to ...?\", "
          "\"Have you ever thought about ...?\", \"What do you think would happen if ...?\""),
        ANSWER,
    ],
    "worth": [
        T("You judge whether a question would be fun to ask a friend out of the blue."),
        SPLIT,
        S("about_you", before=[T("About the user:")]),
        L("conversation", lines=6, before=[T("The end of your last conversation:")],
          empty="The end of your last conversation:\n(none)"),
        L("question", before=[T("{assistant_name} wants to ask:")]),
        T("Would a normal person really ask a friend this, out of the blue? Be strict: most daydreams are too odd "
          "to say out loud.\nScore from 0 to 10:\n- sense: 10 = clear and simple, anyone gets it at once; 5 = you "
          "have to think twice; 0 = confusing, or it mixes things that have nothing to do with each other\n- "
          "interest: 10 = the user would love answering it; 5 = fine but forgettable; 0 = boring, awkward or "
          "silly\nalready_talked_about: true if the conversation above already covered it."),
        ANSWER,
    ],
    "ask": [
        {"t": "locked", "key": "reply_context"},
        L("question", show=False, before=[T(
            "(Stage direction: it's been quiet for a while and your friend is there. A thought popped into your head "
            "and you want to ask them: \"{value}\" Ask it out of the blue the way a real person would, in your own "
            "words, short and curious.)")]),
        ANSWER,
    ],
    # -- asleep --
    "tidy": [
        T("You tidy {assistant_name}'s long-term memory about {about}. Be precise and brief."),
        SPLIT,
        T("MEMORY UNDER REVIEW (saved {saved}, category {category}):\n{memory}\nkeywords: {keywords}\n\n"
          "RELATED EXISTING MEMORIES:\n{related}\n\n"
          "Choose one action for the memory under review:\n- keep: it is clear, concise and correct (one to five "
          "sentences) with good keywords, and no related memory holds the same fact or an older version of it.\n"
          "- rewrite: it needs rewording: remove wasted words, make it clear and concise (one to five sentences, under 150 words) "
          "{wording}fix its category or keywords. Keep who did what to whom, and its tense. Only information "
          "it already contains.\n- merge: it is about the SAME subject (same person, pet, place, thing or event) as "
          "a related memory and repeats, adds to, corrects or changes it (a new favourite replaces the old one: "
          "\"no longer likes X, now prefers Y\" merges with \"loves X\"). Give that memory's number in merge_with and "
          "write ONE combined memory that replaces both and keeps EVERY detail of both, except details that newer "
          "information replaces (e.g. a new city replaces the old one). If they conflict, the more recently saved "
          "information is more likely correct. Never merge memories about different subjects, and never join "
          "unrelated facts into one memory.\nAlways fill memory, keywords (1-5 short retrieval words) and category "
          "with the final version (for keep, repeat them). merge_with is 0 unless the action is merge."),
        ANSWER,
    ],
}

# How each memory is fingerprinted for the search (the "card"); {placeholders} from the memory.
DEFAULT_CARD = "{memory} | About: {about} | Category: {categories} | Emotion: {emotion} | Keywords: {keywords}"

# ---- what Settings shows about each step ---------------------------------------------------------------------
STEPS = [
    # id, group, title, when, model, what happens with the answer, answer format, live entries it can use
    ("emotion", "turn", "Live emotion",
     "While you talk, each time a new piece of speech is heard; and once more with your final words, after the "
     "Judge and the Current situation (its own request).", "subconscious",
     "Your friend's emotion changes (and the emotion video while you talk).",
     "emotion: one of your emotions · intensity: one of the strengths (only if this friend has strengths)",
     ["said", "conversation", "emotion", "emotions", "strengths", "memories_last", "situation", "date_time"]),
    ("imagine", "turn", "Imagine",
     "When you finish talking (1 s of silence). Its own request: nothing else is sent with it (sent with the "
     "emotion, the Current situation leaked into it).", "memory",
     "The 'about' thought is what the memory search looks for; the guess is used only if no real memory is relevant "
     "and the guess itself scores high enough.",
     "about: text · guess: text · subject: 1-4 words · keywords: list · asks_to_remember: true / false",
     ["said", "conversation", "emotion", "situation", "memories_last", "date_time"]),
    ("situation", "turn", "Current situation",
     "When you finish talking, after the Judge, its own request (then the final Live emotion).",
     "subconscious",
     "The Current situation is updated (shown in Settings > Memory); a part that finished is kept for Memories.",
     "changed: true / false · previously · currently · future_plans",
     ["said", "conversation", "situation", "date_time"]),
    ("search", "turn", "Memory search",
     "Right after Imagine. Not a language model: the embedding model compares meaning.", "embedding",
     "The memories found (by meaning and by words) go to the Judge, with the guess.", "", []),
    ("judge", "turn", "Judge",
     "Right after the search (also when nothing was found, to score the guess).", "memory",
     "FriendAlly keeps the memories that score at least the Recall threshold (at most Max recalled). If none do, "
     "the guess is used if it scores at least the threshold, labelled as imagined.",
     "a score 0-1 for each memory: m1, m2, ...", ["said", "thought", "found", "emotion", "date_time"]),
    ("reply", "turn", "Reply",
     "Right after the Judge.", "conversation",
     "Your friend says it (voice and lips), sentence by sentence.",
     "spoken words (up to Max sentences / Max reply tokens)",
     ["said", "chat", "emotion", "memories", "situation", "time_since", "just_met", "getting_to_know",
      "date_time"]),
    ("left_off", "window", "Where we left off",
     "When the window opens (not the first meeting).", "subconscious",
     "Used in the Greeting as 'Where you left off'.", "left_off: text", ["conversation", "date_time"]),
    ("greeting", "window", "Greeting",
     "When the window opens: your friend speaks first. Uses the Reply step's instructions and conversation, then "
     "these entries as the request.", "conversation",
     "Your friend says it.", "spoken words",
     ["just_met", "came_back", "left_off", "emotion", "situation", "date_time"]),
    ("memories", "memory", "Memories",
     "After a reply, when something in the Current situation has finished or old lines leave the memory window.",
     "subconscious",
     "Each crucial fact becomes a memory (about the user, your friend or someone else), unless a nearly identical "
     "one is already stored.",
     "facts: fact · about (user / friend / someone) · crucial · category · category2 · emotion · keywords",
     ["existing", "finished", "leaving", "date_time"]),
    ("about_you", "memory", "About the User",
     "After a reply, when old lines leave the conversation (if 'Let them update About the User' is on).", "subconscious",
     "About the User is rewritten when something lasting and important about you comes up.",
     "changed: true / false · about_you: the paragraph", ["leaving", "date_time"]),
    ("daydream", "daydream", "Daydream",
     "When the sleep timer ticks and the dice say so (Settings > Brain > Daydreaming), only while the window is "
     "open and can hear you.", "subconscious",
     "The question goes to Worth asking?.", "ideas: three ideas · question: one question",
     ["words", "picked", "date_time"]),
    ("worth", "daydream", "Worth asking?",
     "Right after Daydream.", "subconscious",
     "Worth asking: your friend says it (Ask it). Otherwise they go (back) to sleep.",
     "sense and interest 0-10 · already_talked_about: true / false (worth asking: both at least the Daydream "
     "bar in Brain, and not already talked about)", ["question", "conversation", "date_time"]),
    ("ask", "daydream", "Ask it",
     "When the question is worth asking. Uses the Reply step's instructions and conversation, then these "
     "entries as the request.", "conversation",
     "Your friend says it (waking up if asleep).", "spoken words", ["question", "emotion", "date_time"]),
    ("tidy", "sleep", "Tidy memories",
     "While your friend sleeps, for each new memory.", "sleep",
     "The memory is kept, reworded, or merged with a related one.",
     "action: keep / rewrite / merge · merge_with · memory · keywords · category", []),
]
# what every step can add (the app fills them in when a step doesn't have them itself)
ALWAYS = ["conversation", "situation", "emotion", "date_time"]
STEPS = [s[:7] + ((list(dict.fromkeys(s[7] + ALWAYS)) if s[0] not in ("search",) else s[7]),) for s in STEPS]
STEP_INFO = {s[0]: dict(zip(("id", "group", "title", "when", "model", "then", "answer", "live"), s)) for s in STEPS}
COMMON = None             # set by the app: () -> {recent, situation, emotion, identity, about_you} right now
NEEDS = {"conversation": "recent", "chat": "recent", "situation": "situation", "emotion": "emotion"}

LIVE = {  # key: (label, what it contains)
    "said": ("User currently saying", "What the user is saying or typing (so far, while they talk or type)."),
    "conversation": ("Conversation", "The last lines of the conversation, as text (you set how many)."),
    "chat": ("Conversation (chat turns)", "The last lines of the conversation as real chat turns; always after the "
                                          "instructions."),
    "emotion": ("Emotion", "How your friend feels (while you talk: the emotion so far)."),
    "emotions": ("Emotions to choose from", "The emotions this friend can feel (Settings > Emotions)."),
    "strengths": ("Emotion strengths", "Only there when this friend has strengths (slightly / moderately / ...)."),
    "thought": ("The imagined thought", "From Imagine: what it's about, the guess, or the subject (choose the "
                                         "part)."),
    "found": ("Memories found", "What the search found, numbered m1, m2, ... (plus the guess); optionally with "
                                 "how long ago each was made."),
    "memories": ("Memories", "What's remembered this turn (or the labelled guess): as many as the Judge kept "
                             "(Memory > At most), unless you set fewer here."),
    "memories_last": ("Memories from last turn", "What was remembered in your previous turn."),
    "situation": ("Current situation", "What happened just before, what each of you is doing now, and what's "
                                         "planned, with how long ago each was noted."),
    "existing": ("Related memories", "Memories already stored that are close to what's being remembered."),
    "finished": ("What finished", "Parts of the Current situation that have finished since the last memories."),
    "leaving": ("Lines leaving the conversation", "The oldest lines leaving the memory window together (Brain > "
                                                  "Lines leaving at once), plus as many earlier lines as you set, "
                                                  "marked as only there to understand them."),
    "time_since": ("Time since the last chat", "Only there after 2 hours or more (e.g. '3 days ago')."),
    "just_met": ("Just met", "Only there while you're new to each other."),
    "getting_to_know": ("Getting to know you", "Only there now and then (at most every 4th reply) while About the User is "
                                               "nearly empty: a moment to ask about you."),
    "came_back": ("Coming back", "Only there when it isn't the first meeting; the value is how long ago."),
    "left_off": ("Where we left off", "From the Where we left off step."),
    "date_time": ("Date and time", "e.g. 'Sunday 12 October 2026, 3:20 pm'."),
    "words": ("Two random words", "From the word list: daydream_words.txt in FriendAlly's core folder."),
    "picked": ("Two random memories", "Picked at random from everything your friend remembers."),
    "question": ("The question", "From Daydream: what your friend wants to ask."),
}
STORED_LABELS = {"identity": "Identity", "about_you": "About the User", "rules": "Rules"}
PLACEHOLDERS = ("{assistant_name} {user_name} {said} {emotion} {max_sentences} {max_keywords} {categories} {ago} "
                "{left_off} {value}")

# Sample information for Preview (when nothing real has happened yet).
SAMPLE = {
    "said": "Do you remember what my sister's name is?",
    "recent": [{"role": "user", "text": "I'm going to visit my family this weekend."},
               {"role": "assistant", "text": "Oh, that sounds lovely!"},
               {"role": "user", "text": "Yeah, my sister will be there too."},
               {"role": "assistant", "text": "Nice, you two must be close."}],
    "emotion": "happy",
    "strengths": ["slightly", "moderately", "intensely"],
    "emotions": ["neutral", "happy", "sad", "excited", "worried", "laughing"],
    "thought": {"about": "The user has a sister.", "guess": "The user's sister is called Maya.",
                "subject": "the user's sister"},
    "found": [{"memory": "The user's sister Ann lives in Brisbane.", "made_on": "2026-09-02T10:11:00"},
              {"memory": "The user has a dog named Biscuit.", "made_on": "2026-10-01T18:20:00"}],
    "memories": [{"memory": "The user's sister Ann lives in Brisbane."}],
    "memories_last": [{"memory": "The user is visiting family this weekend."}],
    "situation": "Previously (10 minutes ago): The user got home from work.\nCurrently (5 minutes ago): The user "
                 "is cooking dinner; {name} is keeping them company.\nFuture plans: They will watch a film after "
                 "dinner.",
    "existing": "- The user's sister Ann lives in Brisbane.",
    "finished": "The user went to the beach with {name} and they swam out to the rocks.",
    "leaving": "User: My son Jack just started school.\n{name}: Oh wow, how exciting!",
    "leaving_before": ["User: Guess what happened this morning?", "{name}: What happened?"],
    "time_since": "2 days ago", "just_met": "", "came_back": "2 days ago",
    "left_off": "We were talking about their sister's visit.", "asks": True,
    "words": "lighthouse, pancake", "picked": "- The user's dog is a beagle named Biscuit.\n- {name} loves "
    "picking blackberries in summer.", "question": "Do you think Biscuit would like blackberries?",
}
SAMPLE_TIDY = {"about": "the user", "saved": "2026-10-10 18:20", "category": "person",
               "memory": "The user's sister Ann moved to Brisbane last year.", "keywords": "sister, Ann, Brisbane",
               "related": "1. (saved 2026-09-02 10:11, person) The user's sister is called Ann.  keywords: sister, Ann",
               "n_related": 1, "wording": "in the third person with names ('The user ...', '{name} ...'), "}


def clean(data):
    """Saved steps, checked: known steps only, proper entries, and the locked entries always there."""
    steps = {}
    for step, default in DEFAULT_STEPS.items():
        got = (data.get("steps") or {}).get(step)
        if not isinstance(got, list):
            continue
        out = [e for e in (_clean_entry(e) for e in got) if e]
        locked = [e for e in default if e.get("t") in ("split", "locked")]
        for e in locked:
            if not any(x.get("t") == e["t"] and x.get("key") == e.get("key") for x in out):
                if e.get("key") == "answer":
                    out.append(copy.deepcopy(e))
                else:
                    out.insert(0 if e.get("key") == "reply_context" else min(default.index(e), len(out)),
                               copy.deepcopy(e))
        for e in out:                        # locked entries can't be switched off
            if e.get("t") in ("split", "locked"):
                e.pop("on", None)
        steps[step] = out
    stored = {str(k): str(v) for k, v in (data.get("stored") or {}).items()
              if isinstance(v, str) and str(k) not in FILE_STORED and re.fullmatch(r"[\w -]{1,40}", str(k))}
    return {"steps": steps, "stored": stored, "card": str(data.get("card") or DEFAULT_CARD)}


def _clean_entry(e, depth=0):
    if not isinstance(e, dict) or e.get("t") not in ("text", "stored", "live", "split", "locked") or depth > 3:
        return None
    out = {k: e[k] for k in e if k in ("t", "text", "name", "key", "on", "empty", "lines", "max", "part",
                                        "only_if_asked", "guess_label", "show", "tight", "context", "dates")}
    if out["t"] == "live" and out.get("key") not in LIVE and out.get("key") != "said":
        return None
    if out["t"] in ("stored", "live"):
        out["before"] = [x for x in (_clean_entry(s, depth + 1) for s in e.get("before") or []) if x]
        out["after"] = [x for x in (_clean_entry(s, depth + 1) for s in e.get("after") or []) if x]
    return out


# ---- loading / saving a friend's steps -----------------------------------------------------------------------
class Prompts:
    """One friend's steps + stored entries, from <friend>/prompts.json (or their defaults / the built-in ones)."""

    def __init__(self, folder):
        self.folder = Path(folder) if folder else None
        self._cache = (None, None)

    def _file(self, name):
        return self.folder / name if self.folder else None

    def defaults(self):
        """What this friend arrived with (prompts.default.json), else the built-in defaults."""
        f = self._file("prompts.default.json")
        base = {"steps": copy.deepcopy(DEFAULT_STEPS), "stored": {"rules": DEFAULT_RULES}, "card": DEFAULT_CARD}
        if f and f.exists():
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                base["steps"].update(d.get("steps") or {})
                base["stored"].update(d.get("stored") or {})
                base["card"] = d.get("card") or base["card"]
            except Exception:
                pass
        return base

    def current(self):
        f = self._file("prompts.json")
        stamp = (f.stat().st_mtime if f and f.exists() else None,
                 (self._file("prompts.default.json").stat().st_mtime
                  if f and self._file("prompts.default.json").exists() else None))
        if self._cache[0] == stamp and self._cache[1] is not None:
            return self._cache[1]
        data = self.defaults()
        if f and f.exists():
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                data["steps"].update(d.get("steps") or {})       # steps a newer version adds keep their defaults
                data["stored"].update(d.get("stored") or {})
                data["card"] = d.get("card") or data["card"]
            except Exception:
                pass
        self._cache = (stamp, data)
        return data

    def save(self, data):
        out = {"version": VERSION, "upgrades": list(UPGRADES), "steps": data.get("steps") or {},
               "stored": data.get("stored") or {}, "card": data.get("card") or DEFAULT_CARD}
        for k in FILE_STORED:
            out["stored"].pop(k, None)
        self._file("prompts.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
        self._cache = (None, None)

    def restore_defaults(self):
        f = self._file("prompts.json")
        if f and f.exists():
            f.unlink()
        self._cache = (None, None)

    def make_defaults(self):
        """The current steps become this friend's defaults (after an import)."""
        f = self._file("prompts.json")
        if f and f.exists():
            self._file("prompts.default.json").write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
        self._cache = (None, None)

    # ---- save slots: 1-9 hold versions you named; 0 is the default (load only) --------------------------------
    SLOTS = 9

    def _slot_file(self, n):
        return self.folder / "prompt_saves" / f"slot{int(n)}.json"

    def slots(self):
        cur = json.dumps(_comparable(self.current()), sort_keys=True)
        out = [{"n": 0, "name": "Default (what they arrived with)", "saved": "", "used": True,
                "current": json.dumps(_comparable(self.defaults()), sort_keys=True) == cur}]
        for n in range(1, self.SLOTS + 1):
            f = self._slot_file(n)
            try:
                d = json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
            except Exception:
                d = None
            out.append({"n": n, "name": (d or {}).get("name", ""), "saved": (d or {}).get("saved", ""),
                        "used": d is not None,
                        "current": bool(d) and json.dumps(_comparable(d), sort_keys=True) == cur})
        return out

    def save_slot(self, n, name, data):
        if not 1 <= int(n) <= self.SLOTS:
            raise ValueError("choose a slot from 1 to 9 (the default can't be saved over)")
        f = self._slot_file(n)
        f.parent.mkdir(exist_ok=True)
        f.write_text(json.dumps({"name": " ".join(str(name).split())[:40], "saved": time.strftime("%Y-%m-%d %H:%M"),
                                 "version": VERSION, **{k: data[k] for k in ("steps", "stored", "card")}},
                                indent=1, ensure_ascii=False), encoding="utf-8")

    def load_slot(self, n):
        """Slot n becomes the prompts in use (0: the default)."""
        if int(n) == 0:
            self.restore_defaults()
            return
        f = self._slot_file(n)
        if not f.exists():
            raise ValueError("that slot is empty")
        d = json.loads(f.read_text(encoding="utf-8"))
        self.save({**self.defaults(), **{k: d[k] for k in ("steps", "stored", "card") if k in d}})


def _comparable(d):
    return {"steps": d.get("steps") or {}, "stored": d.get("stored") or {}, "card": d.get("card") or DEFAULT_CARD}


def check(data, cfg_values=None):
    """Problems that would stop a step from working: [(step, message)]. Each step is put together with sample
    information, as Preview would."""
    problems = []
    v = {**SAMPLE, **SAMPLE_TIDY, "name": "Friend", "identity": "", "about_you": "", "max_sentences": 3,
         "max_keywords": 6, "categories": "person, place", **(cfg_values or {})}
    for step in DEFAULT_STEPS:
        try:
            msgs = render(step, v, data)
        except Exception as e:
            problems.append((step, f"it can't be put together ({type(e).__name__}: {e})"))
            continue
        if not any(m["role"] == "user" for m in msgs) and step not in ("reply", "greeting"):
            problems.append((step, "there's no request: nothing below the 🔒 line between instructions and request"))
        if not "".join(m["content"] for m in msgs).strip():
            problems.append((step, "it's empty"))
    return problems


ACTIVE = Prompts(None)


def use(folder):
    """The loaded friend's prompts."""
    global ACTIVE
    ACTIVE = Prompts(folder)


# ---- rendering ---------------------------------------------------------------------------------------------
_PH = re.compile(r"\{(\w+)\}")


def _fill(text, values):
    return _PH.sub(lambda m: str(values[m[1]]) if m[1] in values and not isinstance(values[m[1]], (list, dict))
                   else m[0], text)


def with_names(v):
    """{assistant_name} (always known) and {user_name} (from About the User, else "The User"). {name},
    {User_name} and the misspelt {assitant_name} are the same, so prompts written with them keep working."""
    v = dict(v)
    v.setdefault("assistant_name", v.get("name", ""))
    v.setdefault("name", v["assistant_name"])
    v.setdefault("assitant_name", v["assistant_name"])
    if not v.get("user_name"):
        v["user_name"] = user_name(v.get("about_you", ""))
    v.setdefault("User_name", v["user_name"])
    return v


def user_name(about_you):
    """The user's name from About the User ('Name: Steve', 'The User (Steve)', 'their name is Steve'), else
    'The User'."""
    for pat in (r"^\W*name\s*:\s*([A-Z][\w'-]*)", r"\bthe user \(([A-Z][\w'-]*)",
                r"\b(?:their|his|her) name is ([A-Z][\w'-]*)", r"\bthe user is called ([A-Z][\w'-]*)"):
        m = re.search(pat, about_you or "", re.I | re.M)
        if m and m[1].lower() not in ("unknown", "not", "none", "n"):
            return m[1]
    return "The User"


def _lines(records, name, n, user="User"):
    rec = records[-n:] if n else []
    return "\n".join(f"{user if r['role'] == 'user' else name}: {r['text']}" for r in rec)


def speaker(v):
    """How the user's lines are labelled: their name once About the User has it (a small model gave "User: my cat"
    to the friend when the profile said Steve), else "User"."""
    n = v.get("user_name") or user_name(v.get("about_you", ""))
    return n if n != "The User" else "User"


def live_value(e, v):
    """The text a live entry adds ('' = nothing)."""
    k, name = e.get("key"), v.get("name", "")
    if k == "said":
        return v.get("said", "")
    if k == "conversation":
        return _lines(v.get("recent") or [], name, int(e.get("lines", 4)), speaker(v))
    if k == "emotion":
        return v.get("emotion", "")
    if k in ("strengths", "emotions"):
        return ", ".join(v.get(k) or [])
    if k == "thought":
        return ((v.get("thought") or {}).get(e.get("part", "about")) or "")
    if k == "found":             # option: how long ago each was made (off by default: it confused the Judge)
        return "\n".join(f"m{i + 1}: {m['memory']}" + (f" (made {_age(m['made_on'])})" if e.get("dates")
                                                        and m.get("made_on") and _age(m["made_on"]) else "")
                         for i, m in enumerate(v.get("found") or []))
    if k in ("memories", "memories_last"):
        if e.get("only_if_asked") and not v.get("asks"):
            return ""
        out = []
        for m in (v.get(k) or [])[:int(e.get("max") or 99)]:
            text = m["memory"]
            out.append(f"- {e.get('guess_label', GUESS_LABEL)} {text}" if m.get("guess") else f"- {text}")
        return "\n".join(out)
    if k == "leaving":
        text = _fill(str(v.get("leaving") or ""), v)
        n = int(e.get("context") or 0)
        earlier = (v.get("leaving_before") or [])[-n:] if n > 0 and text else []
        if earlier:
            return ("(Earlier lines, only to understand the lines below: already remembered, make no memories from "
                    "them)\n" + _fill("\n".join(earlier), v) + "\n(The lines leaving:)\n" + text)
        return text
    if k in ("situation", "existing", "finished", "time_since", "came_back", "left_off", "words", "picked",
             "question"):
        return _fill(str(v.get(k) or ""), v)
    if k == "getting_to_know":
        return "yes" if v.get("getting_to_know") else ""
    if k == "just_met":
        return "yes" if v.get("just_met") else ""
    if k == "date_time":
        return v.get("date_time") or datetime.now().strftime("%A %d %B %Y, %I:%M %p").replace(" 0", " ")
    return ""


def stored_value(e, v, data):
    name = e.get("name")
    if name in FILE_STORED:
        return v.get(name, "") or ""
    return _fill((data.get("stored") or {}).get(name, ""), v)


def render_entry(e, v, data):
    """One entry -> text ('' = leave out)."""
    if e.get("on") is False:
        return ""
    t = e.get("t")
    if t == "text":
        return _fill(e.get("text", ""), v).strip()
    if t not in ("stored", "live"):
        return ""
    value = (stored_value(e, v, data) if t == "stored" else live_value(e, v)).strip()
    if not value:
        return _fill(e["empty"], v).strip() if e.get("empty") else ""
    vv = {**v, "value": value}
    parts = [render_entry(s, vv, data) for s in e.get("before") or []]
    if e.get("show", True):
        parts.append(value)
    parts += [render_entry(s, vv, data) for s in e.get("after") or []]
    return "\n".join(p for p in parts if p)


def render(step, v, data=None, upto_chat=False):
    """Step -> chat messages [{"role", "content"}]. v: the information for this moment (see live_value)."""
    data = data or ACTIVE.current()
    entries = data["steps"].get(step) or DEFAULT_STEPS[step]
    v = with_names(_common(v, entries))
    messages, role, buf = [], "system", []

    def flush():
        if buf:
            text = buf[0][0]
            for t_, tight in buf[1:]:          # "tight": no blank line before this entry
                text += ("\n" if tight else "\n\n") + t_
            messages.append({"role": role, "content": one_user(text)})
            buf.clear()

    for e in entries:
        if e.get("on") is False:
            continue
        t = e.get("t")
        if t == "split":
            flush()
            role = "user"
            continue
        if t == "locked" and e.get("key") == "reply_context":
            messages += render("reply", v, data, upto_chat=True)
            role = "user"
            continue
        if t == "live" and e.get("key") == "chat":
            flush()
            if upto_chat:
                messages += _chat(v, int(e.get("lines", 40)))
                return messages
            messages += _chat(v, int(e.get("lines", 40)))
            role = "user"
            continue
        text = render_entry(e, v, data)
        if text:
            buf.append((text, bool(e.get("tight"))))
    flush()
    return messages


def _common(v, entries):
    """Anything a step uses that its caller didn't give (the conversation, the situation, the emotion, the roles):
    filled in from the app, so every step can use them."""
    want = {NEEDS.get(e.get("key"), "") for e in entries if e.get("t") == "live"} | \
           {e.get("name") for e in entries if e.get("t") == "stored" and e.get("name") in FILE_STORED}
    missing = {k for k in want if k and k not in v}
    if not missing or COMMON is None:
        return v
    try:
        have = COMMON()
    except Exception:
        return v
    return {**{k: have[k] for k in missing if k in have}, **v}


def one_user(text):
    """'The User, {user_name}' when the user's name isn't known: 'The User', not 'The User, The User'."""
    return text.replace("The User, The User,", "The User").replace("The User, The User", "The User")


def memories_used(step, v, data=None):
    """The memories a step actually shows (its Memories entries: at most / only when asked), e.g. to refresh
    'last recalled' for them."""
    data = data or ACTIVE.current()
    out = []

    def walk(entries):
        for e in entries or []:
            if not isinstance(e, dict) or e.get("on") is False:
                continue
            if e.get("t") == "locked" and e.get("key") == "reply_context":
                walk(data["steps"].get("reply") or DEFAULT_STEPS["reply"])
            if e.get("t") == "live" and e.get("key") == "memories" and \
                    not (e.get("only_if_asked") and not v.get("asks")):
                out.extend(m for m in (v.get("memories") or [])[:int(e.get("max") or 99)] if m not in out)
    walk(data["steps"].get(step) or DEFAULT_STEPS[step])
    return out


def _chat(v, n):
    rec = (v.get("recent") or [])[-n:] if n else []
    return [{"role": "user" if r["role"] == "user" else "assistant", "content": r["text"]} for r in rec]


def as_request(messages):
    """(system, user) text for steps sent as one request (Emotion + Imagine)."""
    system = "\n".join(m["content"] for m in messages if m["role"] == "system")
    user = "\n\n".join(m["content"] for m in messages if m["role"] != "system")
    return system, user


def card_text(m, card=None):
    """A memory as fingerprinted for the search."""
    cats = ", ".join(c for c in (m.get("category"), m.get("category2")) if c and c != "self")
    return _fill(card or ACTIVE.current().get("card") or DEFAULT_CARD, {
        "memory": m["memory"], "about": m.get("about") or "user", "categories": cats or "none",
        "emotion": m.get("emotion") or "none", "keywords": ", ".join(m.get("keywords") or []) or "none"})


def card_id():
    """Changes when the card format changes, so memories are fingerprinted again."""
    import hashlib
    return hashlib.sha1((ACTIVE.current().get("card") or DEFAULT_CARD).encode()).hexdigest()[:6]


# ---- what was sent last, per step ----------------------------------------------------------------------------
PURPOSE_STEP = {"SUB-CLASSIFY": "emotion", "SUB-CLASSIFY+SEARCH": ("emotion", "imagine"),
                "SUB-CLASSIFY+SITUATION": ("emotion", "situation"), "SUB-SEARCH": "imagine",
                "SUB-SCORE": "judge", "LLM-REPLY": "reply", "LLM-GREETING": "greeting",
                "GREETING-LEFT-OFF": "left_off", "SUB-SITUATION": "situation", "WINDOW-MEMORY": "memories",
                "WINDOW-ABOUT-YOU": "about_you", "SLEEP-ABOUT-YOU": "about_you", "SLEEP-REVIEW": "tidy",
                "DAYDREAM": "daydream", "DAYDREAM-WORTH": "worth", "LLM-DAYDREAM": "ask"}
LAST_VALUES = {}          # step -> the information it was last rendered with (for Preview and Test)
TIMES = {}                # step -> recent durations (s)
SENT = {}                 # step -> what was sent last: {time, model, messages, output, seconds}


def remember_values(step, v):
    LAST_VALUES[step] = {k: copy.deepcopy(x) for k, x in v.items() if k != "date_time"}


def remember_sent(purpose, model, messages, output, seconds):
    """Called by the language-model client for every request."""
    steps = PURPOSE_STEP.get(purpose.split(" (")[0]) or ()
    for step in (steps,) if isinstance(steps, str) else steps:      # one request can carry several steps
        SENT[step] = {"time": time.strftime("%H:%M:%S"), "model": model, "messages": messages, "output": output,
                      "seconds": round(seconds, 2), "purpose": purpose}
        TIMES.setdefault(step, []).append(round(seconds, 2))
        del TIMES[step][:-5]


# ---- answer formats (the locked 🔒 entry: sent to the model as a JSON schema) --------------------------------
def answer_schema(step, cfg, v=None):
    """The JSON schema a step's answer must follow (None = spoken words)."""
    v = v or {}
    obj = lambda props: {"type": "object", "required": list(props), "properties": props}
    strs = {"type": "array", "items": {"type": "string"}}
    if step == "emotion":
        props = {"emotion": {"type": "string", "enum": list(cfg["emotion"]["available"])}}
        if cfg["emotion"].get("intensity"):
            props["intensity"] = {"type": "string", "enum": list(cfg["emotion"]["intensity"])}
        return obj(props)
    if step == "imagine":
        return obj({"about": {"type": "string"}, "guess": {"type": "string"}, "subject": {"type": "string"},
                    "keywords": strs, "asks_to_remember": {"type": "boolean"}})
    if step == "judge":
        return obj({f"m{i + 1}": {"type": "number"} for i in range(len(v.get("found") or []))})
    if step == "left_off":
        return obj({"left_off": {"type": "string"}})
    if step == "situation":
        return obj({"changed": {"type": "boolean"}, "previously": {"type": "string"},
                    "currently": {"type": "string"}, "future_plans": {"type": "string"}})
    cats = [c for c in cfg["memory"]["categories"] if c != "self"]
    if step == "memories":
        return obj({"facts": {"type": "array", "items": obj({
            "fact": {"type": "string"}, "about": {"type": "string", "enum": ["user", "friend", "someone"]},
            "crucial": {"type": "boolean"}, "category": {"type": "string", "enum": cats},
            "category2": {"type": "string", "enum": cats + ["none"]}, "emotion": {"type": "string"},
            "keywords": strs})}})
    if step == "daydream":
        return obj({"ideas": strs, "question": {"type": "string"}})
    if step == "worth":
        return obj({"sense": {"type": "integer", "minimum": 0, "maximum": 10},
                    "interest": {"type": "integer", "minimum": 0, "maximum": 10},
                    "already_talked_about": {"type": "boolean"}})
    if step == "about_you":
        return obj({"about_you": {"type": "string"}, "changed": {"type": "boolean"}})   # the profile first
    if step == "tidy":
        if v.get("category") and v["category"] not in cats:
            cats = cats + [v["category"]]
        return obj({"action": {"type": "string", "enum": ["keep", "rewrite", "merge"]},
                    "merge_with": {"type": "integer", "enum": list(range(0, int(v.get("n_related", 0)) + 1))},
                    "memory": {"type": "string"}, "keywords": strs, "category": {"type": "string", "enum": cats}})
    return None


def step_model(step, cfg):
    """Which language model a step uses."""
    kind = STEP_INFO[step]["model"]
    if kind == "conversation":
        return cfg["llm"]["model"]
    if kind == "sleep":
        return cfg["sleep"]["model"]
    if kind == "memory":
        return (cfg.get("recall") or {}).get("model") or cfg["subconscious"]["model"]
    return cfg["subconscious"]["model"]


# ---- migration from the old "prompts" templates (v1.5-v1.9) --------------------------------------------------


def migrate_old(folder, old):
    """Edited prompts from before the Prompt Builder: carry over what maps cleanly (Rules, the time and just-met
    texts, the greetings); report the rest (it falls back to the new defaults)."""
    if not old:
        return []
    p = Prompts(folder)
    data = p.current()
    kept, dropped = [], []
    steps = data["steps"]

    def sub_text(step, key, text):
        for e in steps[step]:
            if e.get("t") == "live" and e.get("key") == key and e.get("before"):
                e["before"][0]["text"] = text
                return True
        return False

    for k, text in old.items():
        if k == "rules":                  # (the YOUR OWN LIFE section is now memories about the friend)
            text = re.sub(r"with\s+YOUR OWN LIFE below\.", "with\nwhat you remember about yourself.", text)
            if " ".join(text.split()) != " ".join(DEFAULT_RULES.split()):
                data["stored"]["rules"] = text
        elif k == "time":
            sub_text("reply", "time_since", text.replace("{ago}", "{value}"))
        elif k == "new_friend":
            sub_text("reply", "just_met", text)
        elif k == "greeting_first":
            sub_text("greeting", "just_met", text)
        elif k == "greeting_back":
            sub_text("greeting", "came_back", text.replace("{ago}", "{value}"))
        else:
            dropped.append(k)
            continue
        kept.append(k)
    p.save(data)
    return dropped
