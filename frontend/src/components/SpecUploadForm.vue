<template>
  <StepCard
    :number="1"
    title="Документація API"
    subtitle="Формальна специфікація (OpenAPI/Swagger), Postman-колекція та/або Markdown — у будь-якому поєднанні"
  >
    <div class="inline-controls">
      <label class="field field--inline">
        <span class="field__label">Проєкт (версії одного проєкту порівнюються між собою)</span>
        <input v-model.trim="project" type="text" class="field__input" :disabled="loading" />
      </label>
      <label class="checkbox">
        <input v-model="useLlm" type="checkbox" :disabled="loading" />
        LLM-екстракція правил з тексту
      </label>
    </div>

    <label class="field">
      <span class="field__label">URL специфікації OpenAPI/Swagger (опційно)</span>
      <input
        v-model.trim="specUrl"
        type="text"
        class="field__input"
        placeholder="https://petstore3.swagger.io/api/v3/openapi.json"
        :disabled="loading"
      />
    </label>

    <label class="field">
      <span class="field__label">...або вставте JSON/YAML специфікацію</span>
      <textarea v-model.trim="specText" class="field__textarea" placeholder='{ "openapi": "3.0.0", ... }' :disabled="loading" />
    </label>

    <details class="more">
      <summary>Додаткові джерела: Postman-колекція і Markdown-документація</summary>
      <label class="field">
        <span class="field__label">Postman-колекція v2.x (JSON)</span>
        <textarea v-model.trim="postmanText" class="field__textarea" placeholder='{ "info": {...}, "item": [...] }' :disabled="loading" />
      </label>
      <label class="field">
        <span class="field__label">Markdown-документація (бізнес-правила, обмеження)</span>
        <textarea v-model="markdownText" class="field__textarea" placeholder="## Orders&#10;A promo code can only be applied when..." :disabled="loading" />
      </label>
      <label class="field">
        <span class="field__label">...або завантажте .md файл</span>
        <input type="file" accept=".md,.markdown,.txt" :disabled="loading" @change="readMarkdown" />
      </label>
    </details>

    <button class="btn" :disabled="loading || !canSubmit" @click="submit">
      <span v-if="loading" class="spinner" />
      {{ loading ? 'Аналіз документації...' : 'Проаналізувати документацію' }}
    </button>
  </StepCard>
</template>

<script setup>
import { computed, ref } from 'vue'

import StepCard from './StepCard.vue'

const emit = defineEmits(['uploaded'])
const props = defineProps({
  loading: { type: Boolean, default: false },
})

const project = ref('default')
const useLlm = ref(true)
const specUrl = ref('')
const specText = ref('')
const postmanText = ref('')
const markdownText = ref('')
const markdownName = ref('docs.md')

const canSubmit = computed(() => Boolean(specUrl.value || specText.value || postmanText.value))

async function readMarkdown(event) {
  const file = event.target.files?.[0]
  if (!file) return
  markdownName.value = file.name
  markdownText.value = await file.text()
}

function submit() {
  if (!canSubmit.value || props.loading) return
  emit('uploaded', {
    project: project.value,
    useLlm: useLlm.value,
    specUrl: specUrl.value,
    specText: specText.value,
    postmanText: postmanText.value,
    markdownText: markdownText.value,
    markdownName: markdownName.value,
  })
}
</script>

<style lang="scss" scoped>
@use '../styles/variables' as v;

.field--inline {
  flex: 1;
  min-width: 220px;
  margin-bottom: 0;
}

.checkbox {
  display: flex;
  gap: v.$spacing-2;
  align-items: center;
  font-size: 0.85rem;
}

.more {
  margin-bottom: v.$spacing-4;

  summary {
    cursor: pointer;
    font-size: 0.85rem;
    color: v.$color-primary-dark;
    margin-bottom: v.$spacing-3;
  }
}
</style>
