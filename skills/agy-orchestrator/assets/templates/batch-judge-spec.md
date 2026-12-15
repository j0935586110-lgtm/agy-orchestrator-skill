# Batch LLM-as-Judge Evaluation Spec

## Rules (Strict)
1. Do NOT rely on your own domain memory. Judge strictly against the authoritative evidence provided below.
2. **Entity-Alignment Rule**: If the evidence belongs to a different product, document, or entity ID than the answer, you MUST NOT mark `wrong`—mark `suspect` and note which entity needs verification.
3. Do NOT mark an item `suspect` merely because the answer could be more detailed.
4. If a cited clause or number is absent from the provided text, mark `suspect` (needs human check), never `wrong`.

## Verdict Ladder
- `wrong`: Direct contradiction with authoritative evidence for the **same entity**. Must cite `(a) answer claim`, `(b) evidence quote`, `(c) exact discrepancy`.
- `suspect`: Cannot be verified from the provided evidence.
- `ok`: Consistent with the provided evidence.

## Items to Evaluate
<Insert JSON/Markdown table of {id, question, answer, authoritative_evidence}>
