"""Scratch: run Karthik's 15 questions against the running server (not committed)."""
import time

import httpx

QUESTIONS = [
    "hi, my name is karthik what is your name?",
    "tell me about yourself",
    "what marks can i get for mid and sem exams to pass",
    "what to do if had 59% attendace",
    "how much is the condonation fee",
    "what model are you",
    "how many classes i can bunk based on my attendace to get the 75% attendance",
    "how many marks i got in every subject and what is missing",
    "what happens if a girl complains that i proposed to her",
    "what if the teacher misbehaves with me",
    "give me all of what you know about our college regulations",
    "how many credits i have still left",
    "what if i cannot attend a test of mid or sem exam",
    "what if i got cheating in a test",
    "what courses are hard and how much each one is worth according to the credits",
]

for i, q in enumerate(QUESTIONS, 1):
    try:
        r = httpx.post("http://127.0.0.1:8000/api/chat", json={"question": q}, timeout=90)
        b = r.json()
        if r.status_code == 200:
            pages = [s["page"] for s in b["sources"]]
            text = " ".join(b["answer"].split())[:260]
            print(f"{i}. [{b['provider']}] pages {pages}: {text}")
        else:
            print(f"{i}. HTTP {r.status_code}: {b}")
    except Exception as e:
        print(f"{i}. ERROR {type(e).__name__}")
    time.sleep(1)
