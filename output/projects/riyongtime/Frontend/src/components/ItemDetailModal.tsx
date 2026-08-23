import { useStore } from '@/store/useStore';
import { Item } from '@/types';
import { cn } from '@/lib/utils';
import { X, Trash2 } from 'lucide-react';

interface Props {
  item: Item;
}

const statusStyles = {
  '正常': 'bg-status-normal-bg text-status-normal',
  '临期': 'bg-status-warn-bg text-status-warn',
  '已过期': 'bg-status-danger-bg text-status-danger',
};

export function ItemDetailModal({ item }: Props) {
  const { closeModal, deleteItem } = useStore();

  const handleDelete = () => {
    deleteItem(item.id);
    closeModal();
  };

  if (!item) {
    return (
      <div className="fixed inset-0 z-50 flex items-center justify-center">
        <div className="fixed inset-0 bg-black/50 animate-overlay-in" onClick={closeModal}></div>
        <div className="relative bg-white rounded-lg shadow-xl w-full max-w-sm m-4 p-6 animate-modal-in">
          <p>物品不存在或已被删除。</p>
          <button onClick={closeModal} className="mt-4 px-4 py-2 bg-primary text-white rounded-md">返回</button>
        </div>
      </div>
    );
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center">
      <div className="fixed inset-0 bg-black/50 animate-overlay-in" onClick={closeModal}></div>
      <div className="relative bg-white rounded-lg shadow-xl w-full max-w-sm m-4 p-6 animate-modal-in">
        <div className="flex justify-between items-start">
          <div className="flex-grow">
            <h2 className="text-2xl font-bold text-gray-800">{item.name}</h2>
            <p className="text-sm text-gray-500 mt-1">{item.category}</p>
          </div>
          <button id="btn-close" onClick={closeModal} className="text-gray-400 hover:text-gray-600 ml-4"><X className="w-5 h-5" /></button>
        </div>

        <div className={cn('mt-4 p-3 rounded-lg font-semibold text-center', statusStyles[item.status])}>
          {item.status === '已过期' ? `已过期 ${Math.abs(item.daysRemaining)} 天` : `剩余 ${item.daysRemaining} 天`}
        </div>

        <div className="mt-4 space-y-2 text-sm text-gray-600">
          <div className="flex justify-between">
            <span>过期日期:</span>
            <span className="font-medium text-gray-800">{item.expirationDate}</span>
          </div>
          {item.productionDate && (
            <div className="flex justify-between">
              <span>生产日期:</span>
              <span className="font-medium text-gray-800">{item.productionDate}</span>
            </div>
          )}
        </div>

        <div className="mt-6">
          <button
            id="btn-delete"
            onClick={handleDelete}
            className="w-full flex items-center justify-center px-4 py-2.5 bg-red-50 border border-red-200 rounded-md text-sm font-medium text-red-600 hover:bg-red-100 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-red-500 transition-colors"
          >
            <Trash2 className="w-4 h-4 mr-2" />
            删除 / 已处理
          </button>
        </div>
      </div>
    </div>
  );
}
