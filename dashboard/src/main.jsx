import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '@fontsource-variable/manrope';
import './index.css';
import SmartVitalsDashboard from './SmartVitalsDashboard.jsx';

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <SmartVitalsDashboard />
  </StrictMode>,
);
