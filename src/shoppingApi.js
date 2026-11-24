export async function shoppingRequest(endpoint, { body, signal, message }) {
  const response = await fetch(endpoint, {
    signal,
    ...(body && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
  }).catch(error => {
    if (error.name === 'AbortError') throw error
    throw new Error(message)
  })
  const data = await response.json().catch(() => null)
  if (!response.ok || !data || typeof data !== 'object') {
    throw new Error(response.status === 400 && data?.error ? data.error : message)
  }
  return data
}
