import useProjects from "../hooks/useProjects";
import LoadError from "./LoadError";

export default function ProjectSelector({ value, onChange }) {
  const { projects, loading, error, retry } = useProjects();

  if (loading) return <div className="text-sm text-dim">Loading projects…</div>;
  if (error) return <LoadError what="the projects" error={error} onRetry={retry} />;

  return (
    <select
      aria-label="Project"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      className="w-full rounded-lg bg-input border border-edge px-2.5 py-1.5 text-sm text-heading focus:border-accent focus:outline-none transition-colors"
    >
      <option value="">Select a project…</option>
      {projects.map((p) => (
        <option key={p.name} value={p.name}>
          {p.display_name || p.name}
        </option>
      ))}
    </select>
  );
}
