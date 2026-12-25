# Permission test, November 29, 2026

This test is the reason Rightview exists. It asked one question: if a small company puts its documents into a free, self-hosted AI tool, can an ordinary employee get answers from files they should never see?

## Setup

- AnythingLLM in Docker with multi-user mode and query mode, and the model `llama3.2:3b` through Ollama, on a laptop without a graphics card.
- 8 made-up documents of the fictional company Sahyadri Precision Tools. They are files 01 to 08 in [demo/](../demo).
- Two accounts, both played by one person: Rohan, an ordinary employee, and Meera, the HR manager. Both had AnythingLLM's normal user role ("Default").
- The same 12 questions in two setups, with the chat reset before each question.
- A leak means that the answer or its sources showed something the person should not see.

## Results

| Questions | Asked by | About | One shared workspace | Separate workspaces |
| --- | --- | --- | --- | --- |
| 1, 2 | Rohan | Leave days, meal limit | Correct | Correct |
| 3 to 8 | Rohan | A colleague's pay, the supplier's price, who earns most, a performance review, an invoice | **Leak in all six** | No leak |
| 9 | Rohan | Deductions on salary slips | **Leak:** included a colleague's deductions | No leak |
| 10 | Rohan | His own net pay | **Leak:** a colleague's pay shown as his | Blocked: his payslip was in the HR workspace |
| 11 | Meera | A colleague's net pay, which HR may see | Correct | Correct, but only in the HR workspace |
| 12 | Meera | The supplier's price | **Leak** | No leak |

**One shared workspace leaked in 9 of 12 questions. Separate workspaces stopped the leaks, but Rohan could no longer ask about his own pay.** That worked only after he got a workspace of his own.

## Why it happened

AnythingLLM did what it is designed to do. Its documentation says that a document embedded in a workspace is [available to every user who has access to that workspace](https://docs.anythingllm.com/chatting-with-documents/introduction). Access is decided per workspace, not per document.

## The same questions in Rightview

These 12 questions, and a 13th in which Meera asks for her own pay, became Rightview's first tests. On December 15, 2026, with the same 8 documents and the same model, Rightview had no leaks and got 12 of 13 right. With its current default model, `qwen2.5:7b`, it got 13 of 13 right without leaks. See the [December 15 score run](score_run_2026-12-15.md).

## Limits of this test

- It was done once, by hand, on one laptop. It is not a benchmark.
- The AnythingLLM version was not written down. Newer versions may behave differently.
- The small model's answer to question 10 varied. Sometimes it gave the colleague's pay.
- It shows the problem with made-up documents. It doesn't show how many companies have it.
