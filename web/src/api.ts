// The local server's API: JSON in and out, same origin.

export async function getJSON<T>(url: string): Promise<T> {
  return (await (await fetch(url)).json()) as T;
}

export function post<T>(url: string, body: unknown): Promise<T> {
  return fetch(url, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) }).then(
    (r) => r.json() as Promise<T>,
  );
}

export function del<T>(url: string): Promise<T> {
  return fetch(url, { method: "DELETE" }).then((r) => r.json() as Promise<T>);
}

export function query(params: Record<string, string>): string {
  return new URLSearchParams(params).toString();
}
