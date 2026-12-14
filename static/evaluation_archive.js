/* Evaluation files are rendered as text, never executed as HTML. */
(function (scope) {
  let generation = 0;
  async function showCompany(symbol, versionId) {
    const request = ++generation;
    const host = document.getElementById('evaluation-archive');
    if (!host) return;
    host.replaceChildren();
    const title = document.createElement('summary');
    title.textContent = 'Evaluation files';
    host.appendChild(title);
    const status = document.createElement('p');
    status.textContent = 'Loading evaluation files…';
    host.appendChild(status);
    try {
      const response = await fetch(`/api/evaluations/${encodeURIComponent(symbol)}`);
      const data = await response.json();
      if (request !== generation) return;
      if (!response.ok) throw new Error(data.error || 'Unable to load evaluation files');
      const accepted = data.accepted_versions[String(versionId)];
      status.textContent = accepted ? `Accepted base version documents: ${accepted.run_id}`
        : 'No verified accepted document set is linked to this version.';
      if ((data.external_overlay_version_ids || []).includes(Number(versionId))) {
        status.textContent += ' External scenario overlays are not covered by this base document set.';
      }
      if (accepted) {
        const list = document.createElement('ul');
        for (const [component, ref] of Object.entries(accepted.components)) {
          const li = document.createElement('li');
          li.append(`${component.replaceAll('_', ' ')}: `, fileLink(symbol, ref.run_id, ref.path));
          if (ref.continued_validity) li.append(` — reused: ${ref.continued_validity}`);
          list.appendChild(li);
        }
        host.appendChild(list);
      }
      for (const evaluation of [...data.evaluations].reverse()) {
        const section = document.createElement('details');
        const heading = document.createElement('summary');
        heading.textContent = `${evaluation.run_id} · ${evaluation.binding_status === 'unverified' ? 'historical binding unverified' : evaluation.status}${evaluation.saved_version_id ? ` · version ID ${evaluation.saved_version_id}` : ''}`;
        section.appendChild(heading);
        if (evaluation.historical && evaluation.research_cutoff_precision === 'date') {
          const cutoff = document.createElement('p');
          cutoff.textContent = `Research cutoff: ${evaluation.research_cutoff} (date only)`;
          section.appendChild(cutoff);
        }
        const list = document.createElement('ul');
        for (const file of Object.values(evaluation.files)) {
          const li = document.createElement('li');
          li.append(fileLink(symbol, evaluation.run_id, file.path), ` (${file.bytes.toLocaleString()} bytes)`);
          list.appendChild(li);
        }
        section.appendChild(list);
        host.appendChild(section);
      }
    } catch (error) {
      if (request === generation) status.textContent = `Evaluation archive: ${error.message}`;
    }
  }
  function fileLink(symbol, run, path) {
    const link = document.createElement('a');
    link.textContent = path;
    link.href = `/api/evaluations/${encodeURIComponent(symbol)}/${encodeURIComponent(run)}/files/${encodeURIComponent(path)}?download=1`;
    link.setAttribute('download', path);
    return link;
  }
  scope.EvaluationArchive = { showCompany };
})(typeof window !== 'undefined' ? window : globalThis);
