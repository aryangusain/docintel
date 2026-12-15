export function SetupMessage({ problems }: { problems: string[] }) {
  return (
    <main className="mx-auto max-w-xl px-6 py-16">
      <h1 className="text-title font-semibold">DocIntel needs setup</h1>
      <p className="mt-2">The app cannot start because its public configuration is incomplete:</p>
      <ul className="mt-3 list-disc space-y-1 pl-6 text-danger">
        {problems.map((p) => (
          <li key={p}>{p}</li>
        ))}
      </ul>
      <p className="mt-4 text-muted">
        Copy <code className="font-mono">frontend/.env.example</code> to{' '}
        <code className="font-mono">frontend/.env</code>, fill in your Supabase project URL and anon
        key, then restart the dev server.
      </p>
    </main>
  )
}
