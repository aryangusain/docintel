import { ExampleFrame } from '../components/ExampleFrame'
import { ComparisonTable } from '../playground/ComparisonTable'
import { compareRows } from '../playground/compare'
import {
  EXAMPLE_CHUNKS,
  EXAMPLE_QUESTION,
  EXAMPLE_STAGES,
  REFUSAL_ANSWER,
  REFUSAL_QUESTION,
} from './examples'

/** A question the documents cannot answer, and the backend's refusal: no citation, no source. */
export function RefusalExample() {
  return (
    <ExampleFrame hint="No passage was relevant enough to answer from.">
      <p className="ml-auto w-fit max-w-[85%] rounded-md bg-raised px-4 py-2.5 text-reading">
        {REFUSAL_QUESTION}
      </p>
      <p className="text-reading">{REFUSAL_ANSWER}</p>
    </ExampleFrame>
  )
}

const ROWS = compareRows({ stages: EXAMPLE_STAGES })

/**
 * The Playground's own comparison table on example data, computed by the same code as the real
 * page. Rows expand to their scores and full text; nothing is fetched.
 */
export function RankingExample() {
  return (
    // On the surface band: a bg frame, so the expanded row's surface panel stands out too.
    <ExampleFrame tone="bg" hint="Select a row to see its scores and text.">
      <p>
        <span className="text-muted">Question: </span>
        {EXAMPLE_QUESTION}
      </p>
      <ComparisonTable rows={ROWS} chunks={EXAMPLE_CHUNKS} />
      <p className="text-small text-muted">
        Here, reranking moves a passage that keyword search missed from 4th to 2nd.
      </p>
    </ExampleFrame>
  )
}
