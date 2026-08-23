import { useMemo } from 'react';
import { useStore } from '@/store/useStore';
import { CATEGORIES, Item } from '@/types';
import { cn } from '@/lib/utils';
import { Plus, Package, Utensils, Pill, Shirt } from 'lucide-react';

const categoryIcons: Record<string, React.ReactNode> = {
  '全部': null,
  '食品': <Utensils className="w-4 h-4 mr-2" />,
  '护肤美妆': <Package className="w-4 h-4 mr-2" />,
  '药品': <Pill className="w-4 h-4 mr-2" />,
  '日用杂货': <Shirt className="w-4 h-4 mr-2" />,
};

const statusStyles = {
  '正常': 'bg-status-normal-bg text-status-normal border-status-normal',
  '临期': 'bg-status-warn-bg text-status-warn border-status-warn',
  '已过期': 'bg-status-danger-bg text-status-danger border-status-danger',
};

export function DashboardScreen() {
  const { items, activeCategory, setCategory, openModal } = useStore();

  const filteredAndSortedItems = useMemo(() => {
    return items
      .filter(item => activeCategory === '全部' || item.category === activeCategory)
      .sort((a, b) => a.daysRemaining - b.daysRemaining);
  }, [items, activeCategory]);

  const handleAddItem = () => openModal('ADD_ITEM');
  const handleViewItem = (item: Item) => openModal('VIEW_ITEM', item.id);

  return (
    <div className="max-w-md mx-auto p-4 pb-24">
      <header className="my-4">
        <h1 className="text-3xl font-bold text-gray-800">我的物品</h1>
        <p className="text-gray-500 mt-1">时刻关注物品效期，告别浪费。</p>
      </header>

      <div className="sticky top-0 bg-gray-50 py-3 z-10">
        <div id="category-tabs" className="flex space-x-2 overflow-x-auto pb-2 -mx-4 px-4">
          {['全部', ...CATEGORIES].map(cat => (
            <button
              key={cat}
              onClick={() => setCategory(cat as '全部' | typeof CATEGORIES[number])}
              className={cn(
                'px-4 py-2 text-sm font-semibold rounded-full whitespace-nowrap transition-colors duration-200 flex items-center',
                activeCategory === cat
                  ? 'bg-primary text-primary-foreground shadow'
                  : 'bg-white text-gray-600 hover:bg-gray-100'
              )}
            >
              {categoryIcons[cat]} {cat}
            </button>
          ))}
        </div>
      </div>

      <main id="item-list" className="mt-4 space-y-3">
        {filteredAndSortedItems.length > 0 ? (
          filteredAndSortedItems.map(item => (
            <button
              key={item.id}
              id={`item-card-${item.id}`}
              onClick={() => handleViewItem(item)}
              className="w-full text-left p-4 bg-white rounded-lg shadow-sm border hover:shadow-md transition-all duration-200 flex items-center space-x-4"
            >
              <div className="flex-grow">
                <p className="font-bold text-gray-800">{item.name}</p>
                <p className="text-sm text-gray-500 mt-1">到期日: {item.expirationDate}</p>
              </div>
              <div className={cn('text-sm font-bold px-3 py-1 rounded-full border text-center', statusStyles[item.status])}>
                {item.status === '已过期' ? '已过期' : `剩 ${item.daysRemaining} 天`}
              </div>
            </button>
          ))
        ) : (
          <div className="text-center py-16 text-gray-500">
            <p>暂无物品，点击右下角添加。</p>
          </div>
        )}
      </main>

      <button
        id="add-fab"
        onClick={handleAddItem}
        className="fixed bottom-6 right-6 bg-primary text-primary-foreground rounded-full w-14 h-14 flex items-center justify-center shadow-lg hover:bg-primary/90 active:scale-95 transition-all duration-200"
        aria-label="添加新物品"
      >
        <Plus className="w-6 h-6" />
      </button>
    </div>
  );
}
