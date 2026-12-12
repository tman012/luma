import { configure } from '@testing-library/react';

// A busy machine (CI, or the server tests running beside these) needs more than the default second.
configure({ asyncUtilTimeout: 5000 });
