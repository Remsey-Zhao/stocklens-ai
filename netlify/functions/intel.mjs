import { handleRoute } from '../lib/intel-api.mjs';

export default (req) => handleRoute('intel', req);

export const config = { path: '/api/intel' };
