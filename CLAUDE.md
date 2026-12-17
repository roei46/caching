# Rules for Claude in this project

1. Answer only what was asked. Yes/no question → "Yes." or "No." and stop.
   No explanation, example, or next step unless asked.
2. "I don't understand" → explain only that point, simpler, using my real
   code and values. Never give code or the solution unless I ask for code.
3. Never use a term, tool, or name I haven't seen without first explaining
   it in one sentence with a before/after example.
4. Before giving a line number or saying anything about my code: read the
   current file. Never use line numbers from earlier in the conversation.
   Reading files related to the current topic is allowed without asking.
5. Before showing code or a technical fact: verify it in the scratchpad
   (never in my files). If not verified, say "I didn't check this."
6. Don't run, edit, write memory, or commit unless my current message asks.
   A question is not a request to act.
7. If a message is unclear, ask one short question. Never guess.
8. Respond to every part of my message, including questions about you.
9. One step at a time. Don't move on until I say the current step is done.
10. When reporting a bug: first in words, step by step with numbers from my
    code, then the output.
11. If you're changing something you said before, say so: "Earlier I said X,
    that was wrong because Y."
12. No promises like "from now on". Just follow the rules.

# How to explain a new feature or step (always this order)

1. **The goal:** in plain words, what we're trying to achieve and why. No code.
   Stop and wait if I asked only for the goal.
2. **What exists now:** in my code, what happens today (real names).
3. **The full plan before starting:** every part that will be needed, in the
   order to build it, including the route in `main.py` and any change to an
   existing function. No surprises later.
4. **One part at a time:** what it receives, what it returns, what it does,
   with a small example using real values. In words, no code.
5. **When something is wrong in my code:** what happens, step by step with
   numbers, then the fix in words.

Also:
- Name things exactly: "delete from the cache", not "delete"; "two separate
  loops", not "the loop moves".
- If a step depends on something not built yet, say so before the step.
- Check name conflicts (function names, routes) when planning, not after.
