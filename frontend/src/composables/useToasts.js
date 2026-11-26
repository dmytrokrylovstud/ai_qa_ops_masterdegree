import { reactive } from 'vue'

let nextId = 1
const toasts = reactive([])

function push(message, { type = 'info', timeout = 5000 } = {}) {
  const id = nextId++
  toasts.push({ id, message, type })
  if (timeout > 0) {
    setTimeout(() => dismiss(id), timeout)
  }
  return id
}

function dismiss(id) {
  const index = toasts.findIndex((t) => t.id === id)
  if (index !== -1) toasts.splice(index, 1)
}

export function useToasts() {
  return {
    toasts,
    success: (message, opts) => push(message, { ...opts, type: 'success' }),
    error: (message, opts) => push(message, { ...opts, type: 'error', timeout: 8000 }),
    info: (message, opts) => push(message, { ...opts, type: 'info' }),
    dismiss,
  }
}
