// The same endpoint works with a server launched before streaming was added.
// Only the response format changes. Inputs and access checks stay identical.
export async function analysisRequest(path, body, token, signal, onProgress) {
  const startedAt = Date.now();
  const response = await fetch("/api/eco/" + path, {
    method:"POST", signal, body:JSON.stringify(body),
    headers:{"Content-Type":"application/json", "X-Map-Import-Token":token, Accept:"application/x-ndjson"},
  });
  const interrupted = "The analysis stopped before all observations arrived. Check the viewer connection and retry.";
  if (!response.ok || !response.headers.get("content-type")?.includes("application/x-ndjson")) {
    const data = await response.json().catch(() => null);
    signal?.throwIfAborted();
    if (path === "terrain-analysis" && response.status === 404) {
      throw new Error("Open a new viewer window with the launcher for terrain comparisons. Leave any active download window open.");
    }
    if (!response.ok || !data) throw new Error(data?.error || interrupted);
    return data;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  // Keep the large final result in chunks until a full line is available.
  // Never re-scan the whole growing result on every network read.
  const parts = [];
  try {
    while (true) {
      const {done, value} = await reader.read();
      signal?.throwIfAborted();
      if (done) throw new Error(interrupted);
      const lines = decoder.decode(value,{stream:true}).split("\n");
      const tail = lines.pop();
      for (const line of lines) {
        signal?.throwIfAborted();
        parts.push(line);
        const item = JSON.parse(parts.join(""));
        parts.length = 0;
        if (item.error) throw new Error(item.error);
        if (item.result !== undefined) return item.result;
        if (item.progress) onProgress?.({...item.progress,startedAt});
      }
      if (tail) parts.push(tail);
    }
  } finally {
    await reader.cancel().catch(() => {});
  }
}
