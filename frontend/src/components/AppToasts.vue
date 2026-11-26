<template>
  <div class="toasts">
    <transition-group name="toast">
      <div v-for="toast in toasts" :key="toast.id" class="toast" :class="`toast--${toast.type}`">
        <span class="toast__icon">{{ icon(toast.type) }}</span>
        <span class="toast__message">{{ toast.message }}</span>
        <button class="toast__close" aria-label="Закрити" @click="dismiss(toast.id)">×</button>
      </div>
    </transition-group>
  </div>
</template>

<script setup>
import { useToasts } from '@/composables/useToasts'

const { toasts, dismiss } = useToasts()

function icon(type) {
  return { success: '✓', error: '✕', info: 'ℹ' }[type] ?? 'ℹ'
}
</script>

<style lang="scss" scoped>
@use '../styles/variables' as v;

.toasts {
  position: fixed;
  top: v.$spacing-4;
  right: v.$spacing-4;
  z-index: 1000;
  display: flex;
  flex-direction: column;
  gap: v.$spacing-2;
  max-width: min(360px, calc(100vw - 2rem));
}

.toast {
  display: flex;
  align-items: flex-start;
  gap: v.$spacing-2;
  padding: v.$spacing-3 v.$spacing-4;
  border-radius: v.$radius-md;
  box-shadow: v.$shadow-md;
  background: v.$color-surface;
  border: 1px solid v.$color-border;
  font-size: 0.85rem;

  &--success {
    background: v.$color-success-soft;
    border-color: color-mix(in srgb, v.$color-success 30%, white);
    color: v.$color-success;
  }

  &--error {
    background: v.$color-danger-soft;
    border-color: color-mix(in srgb, v.$color-danger 30%, white);
    color: v.$color-danger;
  }

  &--info {
    background: v.$color-primary-soft;
    border-color: color-mix(in srgb, v.$color-primary 30%, white);
    color: v.$color-primary-dark;
  }

  &__icon {
    font-weight: 700;
    flex-shrink: 0;
  }

  &__message {
    flex: 1;
    word-break: break-word;
  }

  &__close {
    border: none;
    background: transparent;
    cursor: pointer;
    font-size: 1rem;
    line-height: 1;
    color: inherit;
    opacity: 0.6;
    padding: 0;

    &:hover {
      opacity: 1;
    }
  }
}

.toast-enter-active,
.toast-leave-active {
  transition: all 0.2s ease;
}

.toast-enter-from {
  opacity: 0;
  transform: translateX(16px);
}

.toast-leave-to {
  opacity: 0;
  transform: translateX(16px);
}
</style>
