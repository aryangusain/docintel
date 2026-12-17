import { Bar, BarChart, CartesianGrid, Tooltip, XAxis, YAxis } from 'recharts'

export interface ChartPoint {
  name: string
  value: number | null // null: missing in the run, drawn as no bar
}

interface Props {
  title: string
  data: ChartPoint[]
}

const TICK = { fill: 'var(--color-muted)', fontSize: 12 }

/**
 * One metric across the ablations: a single series in one token colour, so no legend. The
 * table above carries every number; the chart is a secondary view.
 */
export function MetricChart({ title, data }: Props) {
  return (
    <figure className="min-w-0">
      <figcaption className="mb-1 text-small text-muted">{title}</figcaption>
      {/* The values as text, for screen readers; the table above shows them to everyone. */}
      <ul className="sr-only">
        {data.map((d) => (
          <li key={d.name}>
            {d.name}: {d.value === null ? 'missing' : d.value.toFixed(3)}
          </li>
        ))}
      </ul>
      <BarChart
        responsive
        style={{ width: '100%', height: 150 }}
        data={data}
        margin={{ top: 4, right: 4, bottom: 0, left: -24 }}
        accessibilityLayer
      >
        <CartesianGrid vertical={false} stroke="var(--color-divider)" />
        <XAxis
          dataKey="name"
          tick={TICK}
          tickLine={false}
          axisLine={{ stroke: 'var(--color-divider)' }}
          interval={0}
        />
        <YAxis domain={[0, 1]} ticks={[0, 0.5, 1]} tick={TICK} tickLine={false} axisLine={false} />
        <Tooltip
          cursor={{ fill: 'var(--color-raised)' }}
          isAnimationActive={false}
          contentStyle={{
            background: 'var(--color-raised)',
            border: '1px solid var(--color-control)',
            borderRadius: 4,
            color: 'var(--color-text)',
          }}
          labelStyle={{ color: 'var(--color-text)' }}
          itemStyle={{ color: 'var(--color-text)' }}
          formatter={(v) => (typeof v === 'number' ? v.toFixed(3) : 'missing')}
        />
        <Bar
          dataKey="value"
          name={title}
          fill="var(--color-info)"
          maxBarSize={24}
          radius={[4, 4, 0, 0]}
          isAnimationActive={false}
        />
      </BarChart>
    </figure>
  )
}
