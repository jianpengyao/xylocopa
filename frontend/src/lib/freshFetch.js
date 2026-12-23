/**
 * Requests for records that events change too. An answer can be older than an
 * event that came while the request was on its way: what the event said stays.
 */
export function createFreshFetch() {
  const underWay = new Set();
  return {
    /** An event has told these fields of the record with this id. */
    told(id, fields) {
      for (const news of underWay) news.set(id, { ...news.get(id), ...fields });
    },
    /** The answer of the request, a record or a list of them, up to date. */
    async fetch(request) {
      const news = new Map();
      underWay.add(news);
      try {
        const answer = await request();
        const update = (record) => (news.has(record?.id) ? { ...record, ...news.get(record.id) } : record);
        return Array.isArray(answer) ? answer.map(update) : update(answer);
      } finally {
        underWay.delete(news);
      }
    },
  };
}
