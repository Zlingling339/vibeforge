import { useState, useMemo } from 'react';
import { useStore } from '@/store/useStore';
import { CATEGORIES, Category } from '@/types';
import { cn } from '@/lib/utils';
import { getTodayDateString } from '@/lib/utils';
import { X } from 'lucide-react';

export function AddItemModal() {
  const { closeModal, addItem } = useStore();
  const [name, setName] = useState('');
  const [category, setCategory] = useState<Category>('食品');
  const [prodDate, setProdDate] = useState('');
  const [expDate, setExpDate] = useState('');
  const [dateError, setDateError] = useState('');

  const isFormValid = useMemo(() => {
    if (!name.trim() || !expDate) return false;
    if (prodDate && expDate && expDate < prodDate) return false;
    return true;
  }, [name, prodDate, expDate]);

  const handleExpDateChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const newExpDate = e.target.value;
    setExpDate(newExpDate);
    if (prodDate && newExpDate && newExpDate < prodDate) {
      setDateError('过期日期不能早于生产日期');
    } else {
      setDateError('');
    }
  };

  const handleProdDateChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const newProdDate = e.target.value;
    setProdDate(newProdDate);
    if (expDate && newProdDate && expDate < newProdDate) {
      setDateError('过期日期不能早于生产日期');
    } else {
      setDateError('');
    }
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!isFormValid) return;
    addItem({ name, category, productionDate: prodDate, expirationDate: expDate });
    closeModal();
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center">
      <div className="fixed inset-0 bg-black/50 animate-overlay-in" onClick={closeModal}></div>
      <div className="relative bg-white rounded-lg shadow-xl w-full max-w-sm m-4 p-6 animate-modal-in">
        <div className="flex justify-between items-center mb-4">
          <h2 className="text-xl font-bold">添加新物品</h2>
          <button onClick={closeModal} className="text-gray-400 hover:text-gray-600"><X className="w-5 h-5" /></button>
        </div>
        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label htmlFor="item-name" className="block text-sm font-medium text-gray-700">物品名称</label>
            <input
              id="input-name"
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={20}
              required
              className="mt-1 block w-full px-3 py-2 bg-white border border-gray-300 rounded-md shadow-sm placeholder-gray-400 focus:outline-none focus:ring-primary focus:border-primary sm:text-sm"
            />
          </div>
          <div>
            <label htmlFor="item-category" className="block text-sm font-medium text-gray-700">分类</label>
            <select
              id="select-category"
              value={category}
              onChange={(e) => setCategory(e.target.value as Category)}
              className="mt-1 block w-full pl-3 pr-10 py-2 text-base border-gray-300 focus:outline-none focus:ring-primary focus:border-primary sm:text-sm rounded-md"
            >
              {CATEGORIES.map(cat => <option key={cat}>{cat}</option>)}
            </select>
          </div>
          <div>
            <label htmlFor="prod-date" className="block text-sm font-medium text-gray-700">生产日期 (可选)</label>
            <input
              id="input-prod-date"
              type="date"
              value={prodDate}
              onChange={handleProdDateChange}
              max={getTodayDateString()}
              className="mt-1 block w-full px-3 py-2 bg-white border border-gray-300 rounded-md shadow-sm focus:outline-none focus:ring-primary focus:border-primary sm:text-sm"
            />
          </div>
          <div>
            <label htmlFor="exp-date" className="block text-sm font-medium text-gray-700">过期日期 (必填)</label>
            <input
              id="input-exp-date"
              type="date"
              value={expDate}
              onChange={handleExpDateChange}
              min={prodDate || getTodayDateString()}
              required
              className={cn(
                'mt-1 block w-full px-3 py-2 bg-white border rounded-md shadow-sm focus:outline-none sm:text-sm',
                dateError ? 'border-red-500 focus:ring-red-500 focus:border-red-500' : 'border-gray-300 focus:ring-primary focus:border-primary'
              )}
            />
            {dateError && <p className="mt-1 text-sm text-red-600">{dateError}</p>}
          </div>
          <div className="flex justify-end space-x-3 pt-2">
            <button
              id="btn-cancel"
              type="button"
              onClick={closeModal}
              className="px-4 py-2 bg-white border border-gray-300 rounded-md text-sm font-medium text-gray-700 hover:bg-gray-50 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-primary"
            >
              取消
            </button>
            <button
              id="btn-submit"
              type="submit"
              disabled={!isFormValid}
              className="px-4 py-2 border border-transparent rounded-md shadow-sm text-sm font-medium text-white bg-primary hover:bg-primary/90 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-primary disabled:bg-gray-300 disabled:cursor-not-allowed"
            >
              保存
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
