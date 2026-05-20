import { defineConfig } from 'vitepress'

export default defineConfig({
  title: 'TN 2026 Election Analyser',
  description: 'Tamil Nadu Assembly Election 2026 — data-driven post-poll analysis',
  cleanUrls: true,
  lastUpdated: true,

  head: [
    ['meta', { name: 'theme-color', content: '#dc2626' }],
    ['meta', { property: 'og:type', content: 'website' }],
    ['meta', { property: 'og:title', content: 'TN 2026 Election Analyser' }],
  ],

  themeConfig: {
    nav: [
      { text: 'Home', link: '/' },
      { text: 'Findings', link: '/findings/tvk-wave' },
      { text: 'Method', link: '/data/sources' },
      { text: 'GitHub', link: 'https://github.com/muthuishere/tnelection2026' },
    ],

    sidebar: [
      {
        text: 'Overview',
        items: [
          { text: 'TL;DR', link: '/' },
          { text: 'Key numbers', link: '/numbers' },
        ],
      },
      {
        text: 'Findings',
        items: [
          { text: '1. The TVK wave', link: '/findings/tvk-wave' },
          { text: '2. Religion vs swing', link: '/findings/religion' },
          { text: '3. Reservation effect', link: '/findings/reservation' },
          { text: '4. Chennai metro', link: '/findings/geography' },
          { text: '5. Honest limits', link: '/findings/limits' },
        ],
      },
      {
        text: 'Data & Method',
        items: [
          { text: 'Sources', link: '/data/sources' },
          { text: 'Pipeline', link: '/data/pipeline' },
          { text: 'Schema (S3 layout)', link: '/data/schema' },
          { text: 'Reproducibility', link: '/data/reproduce' },
        ],
      },
    ],

    socialLinks: [
      { icon: 'github', link: 'https://github.com/muthuishere/tnelection2026' },
    ],

    footer: {
      message: 'Built from public data — ECI, Census 2011, kracekumar/tn_elections.',
      copyright: 'Methodology open; data attributed per row.',
    },

    search: {
      provider: 'local',
    },
  },
})
