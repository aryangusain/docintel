import type { PlaygroundChunk, StageTrace } from '../playground/api'

/**
 * A labelled example for the landing page (not real data): one question and four passages, as
 * the Playground would show them. Hybrid scores are reciprocal rank fusion with k = 60, the
 * backend default: 1 / (60 + rank), added across semantic and keyword search. Tests recompute
 * them from the two rank lists.
 */
export const EXAMPLE_QUESTION = 'How often should the pump filter be replaced?'
export const EXAMPLE_RRF_K = 60

export const EXAMPLE_CHUNKS: Record<string, PlaygroundChunk> = {
  replace: {
    filename: 'pump-manual.pdf',
    page_number: 18,
    section: null,
    text: '8.2 Filter replacement. Replace the pump filter every 6 months, or sooner if the flow rate drops noticeably. Use only original filters (part F-200).',
    token_count: 38,
  },
  // Answers the question in other words: semantic search finds it, keyword search cannot.
  cartridge: {
    filename: 'quick-start.pdf',
    page_number: 3,
    section: null,
    text: 'Swap the intake cartridge twice a year to keep water flowing freely. A clogged cartridge is the most common cause of weak flow.',
    token_count: 29,
  },
  housing: {
    filename: 'pump-manual.pdf',
    page_number: 17,
    section: null,
    text: '8.1 Opening the filter housing. Switch the pump off and unplug it before you remove the front cover. The filter housing sits behind it.',
    token_count: 33,
  },
  warranty: {
    filename: 'pump-manual.pdf',
    page_number: 31,
    section: null,
    text: '12. Warranty exclusions. The warranty does not cover pump damage caused by a clogged or missing filter.',
    token_count: 24,
  },
}

export const EXAMPLE_STAGES: StageTrace[] = [
  {
    stage: 'dense',
    status: 'ok',
    ms: null,
    items: [
      { chunk_id: 'cartridge', rank: 1, score: 0.842 },
      { chunk_id: 'replace', rank: 2, score: 0.815 },
      { chunk_id: 'housing', rank: 3, score: 0.768 },
      { chunk_id: 'warranty', rank: 4, score: 0.731 },
    ],
  },
  {
    stage: 'keyword',
    status: 'ok',
    ms: null,
    items: [
      { chunk_id: 'replace', rank: 1, score: 0.091 },
      { chunk_id: 'housing', rank: 2, score: 0.061 },
      { chunk_id: 'warranty', rank: 3, score: 0.043 },
    ],
  },
  {
    stage: 'fusion',
    status: 'ok',
    ms: null,
    items: [
      { chunk_id: 'replace', rank: 1, score: 0.032522 }, // 1/62 + 1/61
      { chunk_id: 'housing', rank: 2, score: 0.032002 }, // 1/63 + 1/62
      { chunk_id: 'warranty', rank: 3, score: 0.031498 }, // 1/64 + 1/63
      { chunk_id: 'cartridge', rank: 4, score: 0.016393 }, // 1/61, semantic only
    ],
  },
  {
    stage: 'rerank',
    status: 'ok',
    ms: null,
    items: [
      { chunk_id: 'replace', rank: 1, score: 6.12 },
      { chunk_id: 'cartridge', rank: 2, score: 4.87 },
      { chunk_id: 'housing', rank: 3, score: 1.35 },
      { chunk_id: 'warranty', rank: 4, score: -2.41 },
    ],
  },
]

/**
 * The backend's own refusal (NO_CONTEXT_ANSWER in backend/app/generation/answer.py), word for
 * word; a test compares the two. Sent when no passage is relevant enough to answer from.
 */
export const REFUSAL_ANSWER =
  "I couldn't find anything in your documents that answers this question."
export const REFUSAL_QUESTION = 'What is the noise level of the pump in decibels?'
