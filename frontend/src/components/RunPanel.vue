<template>
  <StepCard :number="4" title="Запуск тестів" subtitle="Виконати згенеровані тести проти реального API">
    <label class="field">
      <span class="field__label">Base URL цільового API</span>
      <input
        v-model.trim="baseUrl"
        type="text"
        class="field__input"
        placeholder="https://petstore3.swagger.io/api/v3"
        :disabled="loading"
      />
    </label>

    <label class="field">
      <span class="field__label">Заголовки за замовчуванням (JSON, опційно)</span>
      <input
        v-model.trim="headersRaw"
        type="text"
        class="field__input"
        placeholder='{"Authorization": "Bearer ..."}'
        :disabled="loading"
      />
      <span v-if="headersError" class="field__hint field__hint--error">{{ headersError }}</span>
    </label>

    <button class="btn" :disabled="loading || !baseUrl" @click="submit">
      <span v-if="loading" class="spinner" />
      {{ loading ? 'Виконання тестів...' : 'Запустити тести' }}
    </button>
  </StepCard>
</template>

<script setup>
import { ref, watch } from 'vue'

import StepCard from './StepCard.vue'

const props = defineProps({
  loading: { type: Boolean, default: false },
  initialBaseUrl: { type: String, default: '' },
})
const emit = defineEmits(['run'])

const baseUrl = ref(props.initialBaseUrl)
const headersRaw = ref('')
const headersError = ref('')

watch(
  () => props.initialBaseUrl,
  (value) => {
    if (value && !baseUrl.value) baseUrl.value = value
  },
)

function submit() {
  headersError.value = ''
  let defaultHeaders = {}
  if (headersRaw.value) {
    try {
      defaultHeaders = JSON.parse(headersRaw.value)
    } catch {
      headersError.value = 'Некоректний JSON у заголовках'
      return
    }
  }
  emit('run', { baseUrl: baseUrl.value, defaultHeaders })
}
</script>

<style lang="scss" scoped>
@use '../styles/variables' as v;

.field__hint--error {
  color: v.$color-danger;
}
</style>
