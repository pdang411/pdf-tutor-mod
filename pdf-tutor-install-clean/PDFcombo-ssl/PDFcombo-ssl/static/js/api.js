export async function request(url, options = {}) {
  const response = await fetch(url, options);
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const body = await response.json();
      message = body.detail || message;
    } catch {}
    throw new Error(message);
  }
  return response;
}

export async function json(url, options = {}) {
  const response = await request(url, {
    ...options,
    headers: { ...(options.headers || {}), ...(options.body ? { "Content-Type": "application/json" } : {}) },
  });
  return response.json();
}

export function formData(url, data) {
  return request(url, { method: "POST", body: data }).then(response => response.json());
}
