// The endpoints of the web API (src/otakrawl/web/app.py), as the playground's forms need them.

export interface Field {
  name: string;
  label: string;
  value: string;
  options?: string[];
  type?: "text" | "number";
  min?: number;
  max?: number;
  step?: string;
  required?: boolean;
  hint?: string;
}

export interface Endpoint {
  id: string;
  title: string;
  text: string;
  /** Fields named in the path, as {name}, go there; the others go in the query. */
  path: string;
  fields: Field[];
}

const limit = (value: string): Field => ({
  name: "limit",
  label: "Limit",
  value,
  type: "number",
  min: 1,
  max: 50,
  required: true,
});
const kind: Field = { name: "kind", label: "Kind", value: "anime", options: ["anime", "manga"] };

export const endpoints: Endpoint[] = [
  {
    id: "titles",
    title: "Find a title",
    text: "Search AniList and MyAnimeList (and MangaDex for manga) at once.",
    path: "/v1/titles",
    fields: [{ name: "query", label: "Title", value: "frieren", required: true }, kind, limit("5")],
  },
  {
    id: "seasons",
    title: "A season",
    text: "The anime of one season, most popular first.",
    path: "/v1/seasons/{year}/{season}",
    fields: [
      { name: "year", label: "Year", value: "2023", type: "number", min: 1940, max: 2100, required: true },
      { name: "season", label: "Season", value: "fall", options: ["winter", "spring", "summer", "fall"] },
      limit("10"),
    ],
  },
  {
    id: "airing",
    title: "Airing soon",
    text: "The next episodes, soonest first. Times are in UTC.",
    path: "/v1/airing",
    fields: [
      { name: "days", label: "Days ahead", value: "2", type: "number", min: 0.1, max: 31, step: "any", required: true },
      { name: "user", label: "AniList user", value: "", hint: "Optional: only what they are watching" },
      limit("10"),
    ],
  },
  {
    id: "list",
    title: "A user's list",
    text: "What someone is watching or reading, from their public AniList list.",
    path: "/v1/users/{user}/list",
    fields: [
      { name: "user", label: "AniList user", value: "", required: true },
      kind,
      {
        name: "status",
        label: "Status",
        value: "current",
        options: ["current", "planning", "completed", "dropped", "paused", "repeating"],
      },
      limit("10"),
    ],
  },
  {
    id: "chapters",
    title: "Manga chapters",
    text: "The newest chapters on MangaDex. Search for a manga to find its ids.mangadex.",
    path: "/v1/manga/{manga_id}/chapters",
    fields: [
      { name: "manga_id", label: "MangaDex ID", value: "a1c7c817-4e59-43b7-9365-09675a149a6f", required: true },
      { name: "language", label: "Language", value: "en", required: true },
      limit("10"),
    ],
  },
];

/** The address of a request, with every value encoded. Empty optional fields are left out. */
export function requestUrl(base: string, endpoint: Endpoint, values: Record<string, string>): string {
  const query = new URLSearchParams();
  let path = endpoint.path;
  for (const { name } of endpoint.fields) {
    const value = (values[name] ?? "").trim();
    if (path.includes(`{${name}}`)) {
      // encodeURIComponent keeps ', which would end the quotes of the curl command.
      path = path.replace(`{${name}}`, () => encodeURIComponent(value).replace(/'/g, "%27"));
    } else if (value) {
      query.set(name, value);
    }
  }
  const search = query.toString();
  return base + path + (search ? `?${search}` : "");
}
