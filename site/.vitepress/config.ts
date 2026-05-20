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
        text: 'Data findings',
        items: [
          { text: 'Cliffhangers (1-vote AC)', link: '/findings/cliffhangers' },
          { text: 'Postal vs EVM (−10.6 pp on TVK)', link: '/findings/postal-vs-evm' },
          { text: 'Round-wise drama (AC 56)', link: '/findings/round-drama' },
          { text: 'Vote-to-seat efficiency', link: '/findings/vote-efficiency' },
          { text: 'Third-front → TVK', link: '/findings/third-front-collapse' },
          { text: 'Kolathur: Stalin\'s loss', link: '/findings/kolathur-drama' },
          { text: 'DMK bled uniformly', link: '/findings/dmk-bastions' },
          { text: 'Where TVK lost (caste map)', link: '/findings/tvk-loss-map' },
        ],
      },
      {
        text: 'Context findings',
        items: [
          { text: 'The TVK wave (levels)', link: '/findings/tvk-wave' },
          { text: 'Religion vs swing', link: '/findings/religion' },
          { text: 'Reservation seats', link: '/findings/reservation' },
          { text: 'Geography', link: '/findings/geography' },
          { text: 'Honest limits', link: '/findings/limits' },
          { text: 'What we got wrong', link: '/findings/we-got-it-wrong' },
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
