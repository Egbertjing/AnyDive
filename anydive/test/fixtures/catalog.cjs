const { Catalog, installed } = require("../../app/applications");
installed.names = new Catalog(
  [
    "Notes",
    "Calendar",
    "Chrome",
    "Google Chrome",
    "Finder",
    "System Settings",
    "Calculator",
    "Safari",
    "Web Browser",
  ].map((name) => ({ names: [name], path: "/" + name })),
).names;
