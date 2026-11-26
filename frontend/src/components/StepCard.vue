<template>
  <section class="step-card" :class="{ 'step-card--disabled': disabled }">
    <header class="step-card__header">
      <span class="step-card__number">{{ number }}</span>
      <div>
        <h2 class="step-card__title">{{ title }}</h2>
        <p v-if="subtitle" class="step-card__subtitle">{{ subtitle }}</p>
      </div>
    </header>
    <div class="step-card__body">
      <slot />
    </div>
  </section>
</template>

<script setup>
defineProps({
  number: { type: [Number, String], required: true },
  title: { type: String, required: true },
  subtitle: { type: String, default: '' },
  disabled: { type: Boolean, default: false },
})
</script>

<style lang="scss" scoped>
@use '../styles/variables' as v;

.step-card {
  background: v.$color-surface;
  border: 1px solid v.$color-border;
  border-radius: v.$radius-lg;
  box-shadow: v.$shadow-sm;
  padding: v.$spacing-6;
  margin-bottom: v.$spacing-6;
  transition: opacity 0.2s ease;

  &--disabled {
    opacity: 0.45;
    pointer-events: none;
  }

  &__header {
    display: flex;
    align-items: flex-start;
    gap: v.$spacing-4;
    margin-bottom: v.$spacing-4;
  }

  &__number {
    flex-shrink: 0;
    display: grid;
    place-items: center;
    width: 2rem;
    height: 2rem;
    border-radius: 50%;
    background: v.$color-primary-soft;
    color: v.$color-primary-dark;
    font-weight: 700;
    font-size: 0.9rem;
  }

  &__title {
    margin: 0;
    font-size: 1.05rem;
    font-weight: 700;
  }

  &__subtitle {
    margin: 0.2rem 0 0;
    font-size: 0.85rem;
    color: v.$color-text-muted;
  }
}
</style>
