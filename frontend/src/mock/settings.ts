export const mockSettings = {
  deepseek: {
    apiBaseUrl: 'https://api.deepseek.com',
    apiKey: '',
    defaultModel: 'deepseek-v4-flash',
    qualityModel: 'deepseek-v4-pro',
    thinkingMode: false,
  },
  retrieval: {
    mode: '本地关键词检索',
    semanticRetrievalEnabled: false,
    provider: '阿里云百炼 text-embedding-v4',
    apiBaseUrl: '',
    apiKey: '',
    modelName: '',
    topK: 5,
    chunkSize: 800,
    chunkOverlap: 120,
  },
  document: {
    storagePath: '~/Documents/zhifan/documents',
    localIndexPath: '~/Documents/zhifan/indexes',
    autoExtractMetadata: true,
  },
}
