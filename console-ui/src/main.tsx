import React from 'react';
import { createRoot } from 'react-dom/client';
import dayjs from 'dayjs';
import 'dayjs/locale/zh-cn';
import './visual/index.css';
import './production/production.css';
import { ProductionApp } from './production/Shell';

dayjs.locale('zh-cn');
createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ProductionApp />
  </React.StrictMode>,
);
