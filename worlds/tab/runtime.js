"use strict";

// Both the workspace and the offline comparison run the repository's Python modules.
async function loadWorkspace() {
  const source = async name => {
    const response = await fetch(name);
    if (!response.ok) throw new Error("Could not load " + name);
    return response.text();
  };
  const modules = ["workspace", "ganglion", "keep", "counts"];
  const [runtime, view, bindings, ...sources] = await Promise.all([
    loadPyodide({indexURL: new URL("./", location.href).href}),
    source("report.py"), source("storage.py"),
    ...modules.map(name => source(name + ".py")),
  ]);
  runtime.FS.mkdir("harness");
  modules.forEach((name, i) => runtime.FS.writeFile("harness/" + name + ".py", sources[i]));
  runtime.FS.mkdir("harness/monitor");
  runtime.FS.writeFile("harness/monitor/workspace.py", view);
  runtime.runPython(bindings);
  return runtime;
}
